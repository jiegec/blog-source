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

先来实现第一版：只支持两个正的 normal 浮点相加，rounding mode 也只支持 round toward zero。既然只有加法，那就按上面说的方法分几步来做：

第一步，找出 A 和 B 中指数更大的那个，记为 X，另一个记为 Y；同时把指数和尾数还原出来：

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

X 是指数更大的那个，接下来把 Y 的尾数右移，右移的位数就是二者指数之差；再把移位后的尾数和 X 的尾数相加：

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

求和之后，因为都是正的 normal 浮点数，只需要考虑两种情况：如果产生进位，尾数就要右移一位，取进位后的 mBits 位作为结果尾数，指数是 X 的指数加一；如果没有进位，就取最高位 1 后面的 mBits 位作为结果尾数，指数就是 X 的指数：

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

最后把指数的 bias 加回去，重新组装成浮点数：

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

第二版在第一版的基础上，把剩下四种 rounding mode 也补上。回忆一下浮点乘法：为了实现各种 rounding mode，需要维护 round bit 和 sticky bit。其中 round bit 是被舍去的最高位，也就是 1/2 LSB；sticky bit 是被舍去的其余位的按位或。

还是分进位和不进位两种情况，看看 round bit 和 sticky bit 分别怎么算。先看不进位的情况：

```
Case 1:
  x.xxxxxxx000 x 2^expX
+ 0.00yyyyyyyy x 2^expX
-------------------------------
  z.zzzzzzzyyy x 2^expX
          ^123
```

`^` 指向的是结果尾数的 LSB，后面标出的三位都来自 Y。按定义，round bit 就是 1 指向的那一位，sticky bit 就是 2 和 3 指向的这两位的按位或。所以这种情况下，只需要根据右移的位数，也就是两个指数之差，从 Y 的尾数里选取对应的位来计算 round bit 和 sticky bit：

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

接下来看进位的情况：

```
Case 2:
  x.xxxxxxx000 x 2^expX
+ 0.00yyyyyyyy x 2^expX
-------------------------------
 z.zzzzzzzzyyy  x 2^(expX+1)
         ^1234
```

进位之后，结果尾数取的是更高一位的那段，LSB 也就比上一种情况更靠左一位：round bit 变成了原来的 LSB（1 指向的位），sticky bit 则是原来的 round bit（2 指向的位）再或上原来的 sticky bit（3 和 4 指向的两位的 OR）：

```scala
      // When carry == 1, sum[0] is the first discarded bit after the
      // addition; otherwise the first discarded bit comes from Y's alignment.
      val roundBit = Mux(carry, step2.sum(0), step2.roundBit)
      // When carry == 1, Y's old round bit is below sum[0], so it becomes
      // sticky.
      val stickyBit =
        Mux(carry, step2.stickyBit | step2.roundBit, step2.stickyBit)
```

无论哪种情况，Y 最低的这几位都只和 X 补上的 000 相加，结果就等于 Y 对应的这几位。这部分只用来计算 rounding，不直接影响保留的尾数，round bit 和 sticky bit 也就很好算了。

接下来计算要不要给尾数加一；如果加一又带来进位，指数还得再调整一次：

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

这里用一个 Mux 就能同时处理加法进位和加一带来的进位这两种情况的指数调整：两种进位不会同时发生。加法进位之后，如果保留下来的尾数全是 1（比如 bf16 中两个指数相同的 `1.1111111` 相加，得到 `11.1111110`，归一化后是 `1.1111111 × 2^(exp+1)`；此时 `carry = 1`，保留的 `resMan` 全是 1，但 `rightShift = 0`，没有任何位被舍去，`roundBit` 和 `stickyBit` 都是 0，`increment = 0`），被舍去的位就一定都是 0，也就不会再加一；只要被舍去的位里有一个 1，尾数就不可能全是 1，加一也不会再进位。

## 第三版：支持负数和 subnormal

第三版就要支持 subnormal，也要支持浮点减法，比如正数加负数。此时，考虑几种情况：

- normal + subnormal 的处理过程基本和 normal + normal 一样，只是 subnormal 的尾数不再补充开头的一
- subnormal + subnormal 或 subnormal - subnormal，这种情况下要看是否溢出到了 normal 范围，如果溢出了，那指数一定是 eMin，不会进位到更高的指数；如果没溢出，那么结果还是 subnormal
- normal - normal/subnormal，此时可能出现尾数的抵消，需要数抵消后的尾数的 leading zero，左移并重新 normalize

这里主要的麻烦在于，如何计算 rounding。对于浮点加法，rounding 只需要考虑被移出去的低位，再根据进位与否来调整，不需要真的把低位的求和算出来，时序比较友好；对于浮点减法，需要等减法算完之后，才知道 leading one 在哪，指数应该是多少，再去找哪里是 LSB，计算 round 和 sticky bit，这就比较复杂，时序不要做。

针对浮点减法，这里就要利用二进制减法的特性，进行分类讨论：

第一种情况，expX >= expY + 2，此时 X 肯定是 normal，那么无论怎么减，leading one 要么不动，最多只需要右移一位（`1.10-0.01=1.01`，`1.00-0.01=0.11`）：

```
Case 1:
  1.xxxxxxx000 x 2^expX
- 0.00yyyyyyyy x 2^expX
-------------------------------
  1.zzzzzzzzzz x 2^expX
          ^123

Case 2:
  1.xxxxxxx000 x 2^expX
- 0.00yyyyyyyy x 2^expX
-------------------------------
   1.zzzzzzzzz x 2^(expX-1)
           ^12
```

此时，rounding 比较简单，根据这两种情况分别算一下 round 和 sticky bit 即可。

第二种情况，expX - expY <= 1，也就是说 expX = expY + 1 或者 expX = expY，这种情况下，可能出现很多个 leading zero，但与此同时，被舍去的位数就特别少了：

```
Case 1:
  x.xxxxxxx x 2^expX
- y.yyyyyyy x 2^expX
-------------------------------
  z.zzzzzzz x 2^expX

Case 2:
  x.xxxxxxx  x 2^expX
- y.yyyyyyy  x 2^expX
-------------------------------
   z.zzzzzz0 x 2^(expX-1)
```

因此，两种情况下，都不需要计算出精确的尾数和或差，而是可以快速地计算出 rounding 所需的 round 和 sticky bit。

如果要计算出精确的尾数和差，这个硬件复杂度可能很高，因为要精确计算，就要左移 X 的尾数，通过补零和 Y 的指数对齐，由于 expX 和 expY 的差值可能会很大，可能需要给 X 补充很多零，这样这个加法器的宽度会很宽。有了精确的和之后，再计算 leading zero count，再进行 rounding，确实可以实现，但硬件开销很大。所以浮点加法并不这么做。而在低精度（比如 FP8）的点积单元里，想尽量保证中间计算的精度，因为指数位数足够少，才可以这样做，把多个乘积全部对齐到一个指数上，进行精确的求和。

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。

