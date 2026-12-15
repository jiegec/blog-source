---
layout: post
date: 2026-12-15
tags: [fp,fpu,ieee754,fadd]
draft: true
categories:
    - hardware
---

# 动手写一个 FPU（2）：浮点加法单元

## 前言

写完[浮点乘法](./write-a-fpu-fmul.md)，接下来看同样常见的浮点加法单元。

<!-- more -->

这一篇的目标是：实现一个符合 IEEE 754 标准的浮点加法单元。

## 浮点加法原理

先分析一下浮点加法要做什么。虽然叫浮点加法，但它也要处理减法：浮点数用符号位和绝对值表示，没法像整数补码那样把加法和减法统一起来，所以浮点加法器实际上既要支持浮点加法，也要支持浮点减法。

从最简单的情况开始：以 bf16 为例，两个正数相加，并且指数相同（expA = expB）：

```
  a.aaaaaaa x 2^expA
+ b.bbbbbbb x 2^expB
-------------------------------
 cc.ccccccc x 2^expA
```

相加后可能会进位，也可能不进。是否进位决定了尾数要不要右移一位，同时指数也要跟着调整。如果 expA 和 expB 不相等，不妨设 expA > expB，那么 A 必然是 normal（如果 A 是 subnormal，它的指数已经是最小的 eMin，不会比 B 还大），此时就要把 B 的尾数右移，让二者的指数一致：

```
  1.aaaaaaa x 2^expA
+ b.bbbbbbb x 2^expB
-------------------------------

right shift b:

  1.aaaaaaa000 x 2^expA
+ 0.00bbbbbbbb x 2^expA
-------------------------------
 cc.cccccccbbb x 2^expA
```

对齐之后依然可能进位，也可能不进，指数还是由 A 来主导。

如果是减法，情况就不一样了。假设还是 expA = expB，且 A 的绝对值大于或等于 B 的绝对值：

```
  a.aaaaaaa x 2^expA
- b.bbbbbbb x 2^expB
-------------------------------
  c.ccccccc x 2^expA
```

这时不但不会进位，反而可能出现很多前导零：`1.1111111 - 1.1111110 = 0.0000001`。因此需要重新 normalize，可能要把尾数左移很多位；如果两个数正好相等，结果则直接变成零。

所以，浮点加法的主要流程是：

1. 找到指数更大的那个数，把另一个数的尾数右移，使二者的指数相等
2. 把对齐后的尾数相加或相减
3. 重新规格化，得到最终结果

## 第一版：仅支持正 normal 浮点和 round toward zero

首先来实现浮点加法的第一版，仅支持两个正的 normal 浮点求和，并且只支持 round toward zero 的 rounding mode。既然只有加法，那就按照上面所说的方法，分如下几步进行实现：

首先，找到 A 和 B 中指数更大的那一个，这里把 X 设置为指数更大的那一个，Y 设置为另一个，同时把指数和尾数的表示恢复出来：

```scala
  val step1 = prefix("step1") {
    new {
      // Split the operands into sign, exponent, and mantissa.
      val (signA, expA, manA) = fmt.decompose(io.a)
      val (signB, expB, manB) = fmt.decompose(io.b)

      // Sort A and B by exponent: the larger exponent becomes X and the
      // smaller becomes Y (A becomes X on ties), so expX >= expY.
      // signX/signY are 1 bit, expX/expY are eBits, and manX/manY are mBits.
      val signX = Wire(UInt(1.W))
      val expX = Wire(UInt(fmt.eBits.W))
      val manX = Wire(UInt(fmt.mBits.W))
      val signY = Wire(UInt(1.W))
      val expY = Wire(UInt(fmt.eBits.W))
      val manY = Wire(UInt(fmt.mBits.W))
      when(expA < expB) {
        // B has the larger exponent field.
        signX := signB
        expX := expB
        manX := manB
        signY := signA
        expY := expA
        manY := manA
      }.otherwise {
        // A has the larger or equal exponent field.
        signX := signA
        expX := expA
        manX := manA
        signY := signB
        expY := expB
        manY := manB
      }

      // Convert the biased exponent field to an unbiased exponent.
      // expXActual/expYActual are SInt(eBits), ranging over [eMin, eMax] =
      // [1 - bias, bias] for normal inputs.  For fp32: 8 bits, [-126, 127].
      val expXActual = expX.asSInt - fmt.bias.S
      val expYActual = expY.asSInt - fmt.bias.S

      // Restore the implicit leading one.  manXActual and manYActual are
      // mBits+1 bits wide and lie in [2^mBits, 2^(mBits+1)).
      val manXActual = manX + (1 << fmt.mBits).U
      val manYActual = manY + (1 << fmt.mBits).U
    }
  }
```

既然 X 是指数更大的那一个，接下来要做的就是，让 Y 的尾数进行右移，右移的尾数就是二者指数之差。右移之后，就可以和 X 的尾数进行求和：

```scala
  val step2 = prefix("step2") {
    new {
      // Align Y to X by right-shifting it by expXActual - expYActual.
      // rightShift: UInt(eBits).
      val rightShift = (step1.expXActual - step1.expYActual).asUInt
      // manYAfterShift is mBits+1 bits wide.  V1 is RTZ, so the bits shifted
      // out of Y are simply discarded.
      val manYAfterShift = step1.manYActual >> rightShift
      // Add the aligned mantissas.  +& preserves the carry bit, so sum is
      // mBits+2 bits wide.
      val sum = step1.manXActual +& manYAfterShift
    }
  }
```

求和以后，因为都是正的 normal 浮点，只需要考虑两种情况：如果进位，那么尾数就要右移一位，选取进位之后的 mBits 位作为尾数，同时指数是 X 的指数加一；如果不进位，那就用最高位的一后面的 mBits 位作为尾数，同时指数就是 X 的指数：

```
Case 1:
  x.xxxxxxx x 2^expX
+ y.yyyyyyy x 2^expY
-------------------------------
  z.zzzzzzz x 2^expX

Case 2:
  x.xxxxxxx x 2^expX
+ y.yyyyyyy x 2^expY
-------------------------------
 z.zzzzzzz  x 2^(expX+1)
```

```scala
  val step3 = prefix("step3") {
    new {
      // Normalize the sum into [1, 2).  carry = sum[mBits+1] is set when the
      // sum is in [2, 4).
      //
      // Example with mBits = 2: 1.10b + 1.10b = 11.00b.
      // sum = 0b110 + 0b110 = 0b1100, carry = sum[3] = 1,
      // resMan = sum[2:1] = 0b10, expAdj = expXActual + 1.
      val carry = step2.sum(fmt.mBits + 1)
      // resMan stores the mBits mantissa bits below the leading one.  It is
      // sum[mBits:1] when carry == 1 and sum[mBits-1:0] otherwise.
      val resMan = Mux(
        carry,
        step2.sum(fmt.mBits, 1),
        step2.sum(fmt.mBits - 1, 0)
      )
      // expAdj is the adjusted unbiased exponent, SInt(eBits).
      // Underflow/overflow are ignored.
      val expAdj = Mux(carry, step1.expXActual + 1.S, step1.expXActual)
    }
  }
```

最后，再把指数的 bias 加回去，组装回浮点数：

```scala
  val step4 = prefix("step4") {
    new {
      // Add the bias and pack the result.  For a normal result, the biased
      // exponent is in [1, 2*bias] (fp32: [1, 254]).
      val resExp = step3.expAdj + fmt.bias.S

      // Always positive.
      val resSign = false.B
      io.res := fmt.compose(
        resSign,
        // Keep the low eBits bits as the exponent field.  Overflow is not
        // handled here.
        resExp.asUInt(fmt.eBits - 1, 0),
        step3.resMan
      )

      // Exception flags are not implemented.
      io.flags := FloatFlags.zero
    }
  }
```

这样就完成了第一版的浮点加法单元。

## 第二版：给第一版增加所有 rounding mode 支持

接下来的第二版，在第一版的基础上，增加剩下四种 rounding mode 的支持。回忆浮点乘法的时候，为了实现各种 rounding mode，需要维护 round bit 和 sticky bit。其中 round bit 是被舍去的最高位，也就是 1/2 LSB，sticky bit 是被舍去的其余位数。

还是考虑进位和不进位的两种情况，看看 round bit 和 sticky bit 都是如何计算的。首先是不进位的情况：

```
Case 1:
  x.xxxxxxx000 x 2^expX
+ 0.00yyyyyyyy x 2^expX
-------------------------------
  z.zzzzzzzyyy x 2^expX
          ^123
```

`^` 所指的就是尾数的 LSB，后面的被舍去的两位都来自 Y，那么根据定义，round bit 就是 1 指向的那一位，sticky bit 就是 2 和 3 指向的这两位的 OR。因此这种情况下，只需要根据右移的尾数，也就是两个指数之差，决定从 Y 的尾数里选取那些位来计算 round bit 和 sticky bit：

```scala
      // roundBit is Y's first discarded bit, at position rightShift-1.
      val roundBit = WireInit(false.B)
      for (i <- 0 until (fmt.mBits + 1)) {
        when(rightShift === (i + 1).U) {
          roundBit := step1.manYActual(i)
        }
      }

      // stickyBit is the OR of all Y bits below the round bit.
      val stickyBit = (Seq
        .tabulate(fmt.mBits + 1) { i =>
          Mux(rightShift > (i + 1).U, step1.manYActual(i), false.B)
        })
        .reduce(_ || _)
```

接下来看另一种情况，如果进位了：

```
Case 2:
  x.xxxxxxx000 x 2^expX
+ 0.00yyyyyyyy x 2^expX
-------------------------------
 z.zzzzzzzzyyy  x 2^(expX+1)
         ^1234
```

这个时候，LSB 是上一种情况更左一位，round bit 变成了原来的 LSB（1 指向的数字），sticky bit 变成了了原来的 round bit（2 指向的数字）或上原来的 sticky bit（3 和 4 指向的数值的 OR）：

```scala
      // When carry == 1, sum[0] is the first discarded bit after the
      // addition; otherwise the first discarded bit comes from Y's alignment.
      val roundBit = Mux(carry, step2.sum(0), step2.roundBit)
      // When carry == 1, Y's old round bit is below sum[0], so it becomes
      // sticky.
      val stickyBit =
        Mux(carry, step2.stickyBit | step2.roundBit, step2.stickyBit)
```

无论哪种情况，Y 最低的几位，总是和 X 的 000 求和，所以这部分结果就等于 Y 对应的这几位，且这部分只会参与到 rounding 当中，不需要参与加法，而且 round bit 和 sticky bit 也可以比较容易地计算出来。

接下来，就是计算是否需要实际加一，然后加一如果带来了进位，还需要进一步调整指数：

```scala
      // Decide whether to increment the truncated mantissa.  The increment is
      // one bit and may carry out of the mantissa.
      val increment = Common.roundingLogic(
        io.roundingMode,
        step1.signA,
        roundBit,
        stickyBit,
        resMan(0)
      )
      // resManAfterPlus: mBits+1.
      val resManAfterPlus = resMan +& increment

      // On mantissa carry, clear the mantissa and increment the exponent.
      // resManFinal: mBits.
      val carryAfterPlus = resManAfterPlus(fmt.mBits)
      val resManFinal =
        Mux(carryAfterPlus, 0.U(fmt.mBits.W), resManAfterPlus(fmt.mBits - 1, 0))

      // expAdj is the adjusted unbiased exponent, SInt(eBits).
      // Underflow/overflow are ignored.
      val expAdj =
        Mux(carry || carryAfterPlus, step1.expXActual + 1.S, step1.expXActual)
```

这里用一个 Mux 来同时处理加法进位和因加一导致的进位两种情况的指数求和，这是因为：两种情况不会同时发生，加法进位以后，低位不可能是全一，所以再加一次一不会导致第二次的进位。

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。

