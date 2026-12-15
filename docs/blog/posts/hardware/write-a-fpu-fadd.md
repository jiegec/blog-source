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

这就是浮点加法单元常用的 dual path 设计：far path 处理指数之差比较大的情况，此时不会出现大量的尾数相消，指数的可能性只有少数几种，于是 rounding 也比较好做；close path（又称 near path）处理指数之差比较小的情况，此时可能会出现大量的尾数相消的情况，指数的可能性很多，但被舍去的位也很少，甚至没有，可以直接算出精确值。

下面来到代码部分。首先是处理输入的 normal 或 subnormal，分别恢复出 exponent 和 mantissa：

```scala
  val step1 = prefix("step1") {
    new {
      // Split the operands into sign, exponent, and mantissa.
      val (signA, expA, manA) = fmt.decompose(io.a)
      val (signB, expB, manB) = fmt.decompose(io.b)

      // Classify the operands.
      val (isZeroA, isSubnormalA, isInfA, isNaNA, isQNaNA, isSNaNA) =
        fmt.classify(expA, manA)
      val (isZeroB, isSubnormalB, isInfB, isNaNB, isQNaNB, isSNaNB) =
        fmt.classify(expB, manB)

      // Convert the biased exponent field to an unbiased exponent.
      // expAActual/expBActual are SInt(eBits), ranging over [eMin, eMax] =
      // [1 - bias, bias] for normal/subnormal inputs.  For fp32: 8 bits,
      // [-126, 127].
      val expAActual =
        Mux(isSubnormalA, (1 - fmt.bias).S, expA.asSInt - fmt.bias.S)
      val expBActual =
        Mux(isSubnormalB, (1 - fmt.bias).S, expB.asSInt - fmt.bias.S)

      // Restore the implicit leading one for normal inputs.  manAActual and
      // manBActual are mBits+1 bits wide; normal values have bit mBits set.
      val manAActual = Mux(isSubnormalA, manA, manA + (1 << fmt.mBits).U)
      val manBActual = Mux(isSubnormalB, manB, manB + (1 << fmt.mBits).U)

      // Sort A and B by exponent field: A becomes X on ties.  At the
      // subnormal/min-normal boundary the exponent fields can differ while the
      // actual exponents are equal; expDiff is still computed from the actual
      // exponents below.
      val signX = Wire(UInt(1.W))
      val expXActual = Wire(SInt(fmt.eBits.W))
      val manXActual = Wire(UInt((fmt.mBits + 1).W))
      val signY = Wire(UInt(1.W))
      val expYActual = Wire(SInt(fmt.eBits.W))
      val manYActual = Wire(UInt((fmt.mBits + 1).W))
      val expDiff = Wire(UInt(fmt.eBits.W))
      val bLarger = expA < expB
      when(bLarger) {
        // B has the larger exponent field.
        signX := signB
        expXActual := expBActual
        manXActual := manBActual
        signY := signA
        expYActual := expAActual
        manYActual := manAActual
        expDiff := (expBActual - expAActual).asUInt
      }.otherwise {
        // A has the larger or equal exponent field.
        signX := signA
        expXActual := expAActual
        manXActual := manAActual
        signY := signB
        expYActual := expBActual
        manYActual := manBActual
        expDiff := (expAActual - expBActual).asUInt
      }

      // Different signs mean that the mantissas are subtracted.
      val subtract = signA =/= signB
    }
  }
```

接下来，考虑 far path，也就是指数之差比较大，expDiff >= 2 的情况。此时，就让 Y 的尾数右移，使得 Y 的指数和 X 的指数相等，然后进行加法或减法的计算。为了实现减法，这里的做法是，取 Y 的相反数，也就是取反加一，再进行右移，留下来的部分和 X 的尾数求和。由于此时既实现了加法又实现了减法，所以最高位的一有三种情况：一是因为加法进位，二是位置不变，三是因为减法，最高位的一往右走了一位。为了解决这三种情况，此时额外引入了一个 guard bit，此时 guard bit 是 1/2 LSB，round bit 是 1/4 LSB，sticky bit 是剩下的位的按位或。这三个 bit 是从 Y 的低位里取出来，用于计算最终的 round 和 sticky bit。至于为什么要多引入一个 guard bit，是为了往结果的尾数补一个原来从 Y 移出来的部分：

```
Case 1:
  x.xxxxxxx0000 x 2^expX
+ 0.000yyyyyyyy x 2^expX
           GRSS
-------------------------------
 z.zzzzzzzzzzzz x 2^(expX+1)
         ^rssss

Case 2:
  x.xxxxxxx0000 x 2^expX
+ 0.000yyyyyyyy x 2^expX
           GRSS
-------------------------------
  z.zzzzzzzzzzz x 2^expX
          ^rsss

Case 3:
  x.xxxxxxx0000 x 2^expX
- 0.000yyyyyyyy x 2^expX
           GRSS
-------------------------------
   z.zzzzzzzzzz x 2^expX
           ^rss
```

G 对应 guard，也就是 Y 对齐后被舍去的最高位；R 是 round，Y 对齐后被舍去的次高位，S 是其余位的 sticky bit。根据 GRS，在三种 case 下算出来不同的最终用于 rounding 的 r（小写 r 代表最终的 round）和 s（小写 s 代表最终的 sticky），下面是推导：

- Case 1，进位，那么 r 等于求和的 LSB，s 等于 G | R | S
- Case 2，最高位的一位置不变，那么 r 等于 G，s 等于 R | S
- Case 3，最高位的一往右一位，那么 G 要成为求和的最低位，r 等于 R，s 等于 S

所以 guard bit 的用途就是为了在 case 3 的时候，在保留原来求和的最低位的同时，再多保留一位用于 round bit。但实际 rounding 的时候，只用到了 round 和 sticky 两个位的信息。

对应代码如下：

```scala
  // Far case: expDiff >= 2
  val step2_far = prefix("step2_far") {
    new {
      // Both X and Y fit in mBits+2 bits.  X is used as an unsigned addend;
      // Y keeps the extra sign bit for negation and arithmetic right shift.
      val manXSigned =
        step1.manXActual.pad(fmt.mBits + 2)
      // For subtraction, negate Y.
      val manYSigned = Mux(
        step1.subtract,
        -step1.manYActual.pad(fmt.mBits + 2),
        step1.manYActual.pad(fmt.mBits + 2)
      )

      // Align Y to X by right-shifting it by expDiff.  The shifted-out part
      // of Y contributes guardBit (the first discarded bit), roundBit (the
      // second discarded bit), and stickyBit (the OR of all lower discarded
      // bits).  Use an arithmetic right shift.
      val manYAfterShift =
        (manYSigned.asSInt >> step1.expDiff).asUInt

      // guardBit is Y's first discarded bit, at position expDiff-1.
      val guardBit = WireInit(false.B)
      for (i <- 0 until (fmt.mBits + 2)) {
        when(step1.expDiff === (i + 1).U) {
          guardBit := manYSigned(i)
        }
      }
      // If expDiff shifts out the whole operand, all discarded bits are sign
      // extension, so use the sign bit.
      when(step1.expDiff >= (fmt.mBits + 3).U) {
        guardBit := manYSigned(fmt.mBits + 1)
      }

      // roundBit is Y's second discarded bit, at position expDiff-2.
      val roundBit = WireInit(false.B)
      for (i <- 0 until (fmt.mBits + 2)) {
        when(step1.expDiff === (i + 2).U) {
          roundBit := manYSigned(i)
        }
      }
      // Same sign-extension rule as guardBit.
      when(step1.expDiff >= (fmt.mBits + 4).U) {
        roundBit := manYSigned(fmt.mBits + 1)
      }

      // stickyBit is the OR of all Y bits below the round bit.
      val stickyBit = (Seq
        .tabulate(fmt.mBits + 2) { i =>
          Mux(step1.expDiff > (i + 2).U, manYSigned(i), false.B)
        })
        .reduce(_ || _)

      // Add the aligned mantissas.  Both operands and the sum fit in mBits+2
      // bits; expDiff >= 2 keeps the positive sum below 2^(mBits+2).
      val sum = manXSigned + manYAfterShift

      // Mantissa bits of the result; width: mBits.
      val resMan = Wire(UInt(fmt.mBits.W))
      // The exponent of the result, width: eBits.
      val resExp = Wire(SInt(fmt.eBits.W))

      // Round/sticky bits after normalization.
      val roundBitAfterShift = Wire(Bool())
      val stickyBitAfterShift = Wire(Bool())

      // Normalize according to the position of the leading one.  It can be at
      // bit mBits-1, mBits, or mBits+1.
      // Case 1: the leading one is at mBits+1.
      when(sum(fmt.mBits + 1)) {
        resMan := sum(fmt.mBits, 1)
        resExp := step1.expXActual + 1.S
        // roundNew = the LSB shifted out.
        roundBitAfterShift := sum(0)
        // stickyNew = sticky | round | guard.
        stickyBitAfterShift := stickyBit | roundBit | guardBit
      }.elsewhen(sum(fmt.mBits)) {
        // Case 2: the leading one is at mBits.
        resMan := sum(fmt.mBits - 1, 0)
        resExp := step1.expXActual
        // roundNew = guard.
        roundBitAfterShift := guardBit
        // stickyNew = sticky | round.
        stickyBitAfterShift := stickyBit | roundBit
      }.otherwise {
        // Case 3: the leading one is at mBits-1.
        resMan := Cat(sum(fmt.mBits - 2, 0), guardBit)
        resExp := step1.expXActual - 1.S
        // roundNew = round.
        roundBitAfterShift := roundBit
        // stickyNew = sticky.
        stickyBitAfterShift := stickyBit
      }

      // The result has the sign of X.
      val resSign = step1.signX
    }
  }
```

接下来是 close path，即 expDiff <= 1，那么 expDiff 只能是 0 或者 1。既然如此，让 X 的尾数不变（expDiff=0）或者左移一位（expDiff=1），然后和 Y 的尾数求和，这样就可以得到精确的尾数了。如果尾数是负数，那就再取反，得到它的绝对值。分类讨论绝对值的几种情况：

1. 绝对值恰好是零：那结果就是零，按规则计算一下符号
2. 最高位的一进位或最高位的一位置不变：可以比较容易地找到结果的尾数部分，round bit 和 sticky bit 对应哪些位
3. 出现了抵消，那就需要统计开头零的个数，尾数左移，实现规格化

最后，再判断一下结果落在了 normal 还是 subnormal 的指数范围，如果是 subnormal，那么左移的位数还要从指数计算出来。

对应代码：

```scala
  // Close case: expDiff <= 1
  val step2_close = prefix("step2_close") {
    new {
      // Align both mantissas to expY.  X is shifted left by expDiff (0 or 1),
      // so X needs at most mBits+2 bits; pad it to mBits+3 for the sign.  Y
      // fits in mBits+3 as a signed value.
      val manXSigned = Mux(
        step1.expDiff === 0.U,
        step1.manXActual,
        step1.manXActual << 1
      ).pad(fmt.mBits + 3).asSInt

      // For subtraction, negate Y.
      val manYSigned = Mux(
        step1.subtract,
        -step1.manYActual.pad(fmt.mBits + 3),
        step1.manYActual.pad(fmt.mBits + 3)
      ).asSInt

      // Compute the exact sum.  +& preserves the carry bit needed by the
      // expDiff = 1 addition case.
      val sum = manXSigned +& manYSigned

      // Compute the magnitude of the exact sum and the result sign.
      val sumNegative = sum < 0.S
      // sumAbsolute holds the magnitude.  Subtraction needs mBits+2 bits;
      // addition with expDiff = 1 can reach bit mBits+2, so keep mBits+3.
      val sumAbsolute = Mux(sumNegative, -sum, sum)(fmt.mBits + 2, 0)

      // Mantissa bits of the result; width: mBits.
      val resMan = Wire(UInt(fmt.mBits.W))
      // The exponent of the result, width: eBits.
      val resExp = Wire(SInt(fmt.eBits.W))

      // Round/sticky bits selected by step3.
      val roundBitAfterShift = Wire(Bool())
      val stickyBitAfterShift = Wire(Bool())

      // Exact cancellation must produce zero, regardless of expNorm.
      val sumIsZero = sumAbsolute === 0.U

      // Exact cancellation gives +0, except under RDN where it gives -0.
      val resSign = Mux(
        sumIsZero,
        (step1.subtract && io.roundingMode === RoundingMode.RDN).asUInt,
        step1.signX ^ sumNegative
      )

      when(sumIsZero) {
        resMan := 0.U
        // -bias makes step4's + bias produce exponent field 0.
        resExp := (-fmt.bias).S
        roundBitAfterShift := 0.U
        stickyBitAfterShift := 0.U
      }.elsewhen(sumAbsolute(fmt.mBits + 2)) {
        // Addition with expDiff = 1 overflowed into bit mBits+2.
        resMan := sumAbsolute(fmt.mBits + 1, 2)
        resExp := step1.expYActual + 2.S
        roundBitAfterShift := sumAbsolute(1)
        stickyBitAfterShift := sumAbsolute(0)
      }.elsewhen(sumAbsolute(fmt.mBits + 1)) {
        // Leading one at mBits+1; shift right by one and keep bit 0 as round.
        resMan := sumAbsolute(fmt.mBits, 1)
        resExp := step1.expYActual + 1.S
        roundBitAfterShift := sumAbsolute(0)
        stickyBitAfterShift := 0.U
      }.otherwise {
        // Leading one at mBits or below; normalize by shifting left.
        // Count leading zeros in the range [0, mBits].
        val leadingZeros = Wire(UInt(log2Ceil(fmt.mBits + 2).W))
        // Exact zero was handled above, so at least one bit is 1.
        leadingZeros := DontCare
        for (i <- 0 until (fmt.mBits + 1)) {
          when(sumAbsolute(i)) {
            leadingZeros := (fmt.mBits - i).U
          }
        }

        // leadingZeros is unsigned, so pad it before converting to signed.
        // -& keeps enough width for the underflow of a subnormal result.
        val expNorm = step1.expYActual -& leadingZeros
          .pad(log2Ceil(fmt.mBits + 2) + 1)
          .asSInt

        // Check if the result is in the subnormal range.
        val outputSubnormal = expNorm < fmt.eMin.S
        when(outputSubnormal) {
          // Subnormal result: shift to the subnormal quantum.  The exact sum
          // is already aligned to expY, so no round/sticky bits are needed.
          val leftShift = (step1.expYActual - fmt.eMin.S).asUInt
          resMan := (sumAbsolute << leftShift)(fmt.mBits - 1, 0)
          // -bias makes step4's + bias produce exponent field 0.
          resExp := (-fmt.bias).S
          roundBitAfterShift := 0.U
          stickyBitAfterShift := 0.U
        }.otherwise {
          // Normal result: left-normalize the exact sum.  No bits are lost.
          resMan := (sumAbsolute << leadingZeros)(fmt.mBits - 1, 0)
          resExp := expNorm
          roundBitAfterShift := 0.U
          stickyBitAfterShift := 0.U
        }
      }
    }
  }
```

接着，就是根据 expDiff 的范围选择从哪一条路径获得计算结果，进行 rounding 和可能的进位处理：

```scala
  // Select the far/close result, then round once for both paths.
  val step3 = prefix("step3") {
    new {
      // The only path-selection criterion is expDiff; close handles both
      // addition and subtraction.
      val useFar = step1.expDiff >= 2.U

      val resSign = Mux(useFar, step2_far.resSign, step2_close.resSign)
      val resExp = Mux(useFar, step2_far.resExp, step2_close.resExp)
      val resMan = Mux(useFar, step2_far.resMan, step2_close.resMan)
      val roundBitAfterShift = Mux(
        useFar,
        step2_far.roundBitAfterShift,
        step2_close.roundBitAfterShift
      )
      val stickyBitAfterShift = Mux(
        useFar,
        step2_far.stickyBitAfterShift,
        step2_close.stickyBitAfterShift
      )

      // Decide whether to increment the truncated mantissa.  The increment is
      // one bit and may carry out of the mantissa.
      val increment = Common.roundingLogic(
        io.roundingMode,
        resSign,
        roundBitAfterShift,
        stickyBitAfterShift,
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
        Mux(carryAfterPlus, resExp + 1.S, resExp)
    }
  }
```

这样，就成功通过 far path 和 close path 的处理，在硬件开销较小的情况下，通过分类讨论，实现了正确的计算。

## 第四版：支持 zero、infinity 和 NaN

第四版，把最后缺失的 zero、infinity 和 NaN 的支持补上，分为两部分：一是检测指数是否溢出，如果溢出了，结果要设为 infinity，此时需要扩展部分指数计算的位数，从而能否检测是否溢出了；二是处理输入的几种特殊情况，给出相应的结果。过程和浮点乘法类似，这里就不赘述了，直接给出判断各特殊情况的代码：

```scala
  val step4 = prefix("step4") {
    new {
      // Biased exponent of the finite result.
      val resExp = Wire(UInt(fmt.eBits.W))

      // Mantissa of the finite result; overflow uses the maxFinite mantissa.
      val resManFinal = Wire(UInt(fmt.mBits.W))

      // Handle exponent overflow.  Select infinity or the largest finite
      // value from the rounding mode and result sign:
      //   RNE: infinity
      //   RNA: infinity
      //   RUP: +infinity, -maxFinite
      //   RDN: +maxFinite, -infinity
      //   RTZ: maxFinite
      // maxFinite has biased exponent 2^eBits-2 and all-ones mantissa.
      // step3.expAdj is one bit wider than the exponent field, so overflow is
      // still visible here.
      when(step3.expAdj > fmt.eMax.S) {
        // Overflow result depends on the rounding mode and sign.
        when(io.roundingMode === RoundingMode.RDN) {
          // Toward negative infinity.
          when(step3.resSign === 0.U) {
            // Positive result: maxFinite.
            resExp := fmt.expMaxFinite
            resManFinal := fmt.manMaxFinite
          }.otherwise {
            // Negative result: infinity.
            resExp := fmt.expInf
            resManFinal := fmt.manInf
          }
        }.elsewhen(io.roundingMode === RoundingMode.RUP) {
          // Toward positive infinity.
          when(step3.resSign === 0.U) {
            // Positive result: infinity.
            resExp := fmt.expInf
            resManFinal := fmt.manInf
          }.otherwise {
            // Negative result: maxFinite.
            resExp := fmt.expMaxFinite
            resManFinal := fmt.manMaxFinite
          }
        }.elsewhen(io.roundingMode === RoundingMode.RTZ) {
          // Toward zero: maxFinite.
          resExp := fmt.expMaxFinite
          resManFinal := fmt.manMaxFinite
        }.otherwise {
          // RNE/RNA: infinity.
          resExp := fmt.expInf
          resManFinal := fmt.manInf
        }
      }.otherwise {
        // Convert the unbiased exponent back to the biased field.
        resExp := (step3.expAdj + fmt.bias.S).asUInt
        resManFinal := step3.resManFinal
      }

      // Select the final result from the special-value cases.  NaN has
      // priority, then infinity, then zero; otherwise use the finite path.
      // Every branch below assigns all three fields.
      // Widths: finalSign 1 bit, finalExp eBits, finalMan mBits.
      val finalSign = Wire(Bool())
      val finalExp = Wire(UInt(fmt.eBits.W))
      val finalMan = Wire(UInt(fmt.mBits.W))
      when(step1.isNaNA || step1.isNaNB) {
        // A or B is NaN: canonical qNaN.
        finalSign := false.B
        finalExp := fmt.expQNaN
        finalMan := fmt.manQNaN
      }.elsewhen(step1.isInfA && step1.isInfB) {
        // A and B are both infinity: infinity if same sign, qNaN otherwise.
        when(step1.signA === step1.signB) {
          finalSign := step1.signA
          finalExp := fmt.expInf
          finalMan := fmt.manInf
        }.otherwise {
          finalSign := false.B
          finalExp := fmt.expQNaN
          finalMan := fmt.manQNaN
        }
      }.elsewhen(step1.isInfA) {
        // A is infinity, B is not: infinity with sign of A.
        finalSign := step1.signA
        finalExp := fmt.expInf
        finalMan := fmt.manInf
      }.elsewhen(step1.isInfB) {
        // B is infinity, A is not: infinity with sign of B.
        finalSign := step1.signB
        finalExp := fmt.expInf
        finalMan := fmt.manInf
      }.elsewhen(step1.isZeroA && step1.isZeroB) {
        // Both operands are zero: same-sign zeros keep their sign; opposite
        // signs produce +0, except under RDN where the result is -0.
        when(step1.signA === step1.signB) {
          finalSign := step1.signA
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }.otherwise {
          finalSign := io.roundingMode === RoundingMode.RDN
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }
      }.elsewhen(step1.isZeroA) {
        // A is zero, B is not: use B.
        finalSign := step1.signB
        finalExp := step1.expB
        finalMan := step1.manB
      }.elsewhen(step1.isZeroB) {
        // B is zero, A is not: use A.
        finalSign := step1.signA
        finalExp := step1.expA
        finalMan := step1.manA
      }.otherwise {
        // Both operands are finite non-zero.
        finalSign := step3.resSign
        finalExp := resExp
        finalMan := resManFinal
      }
      io.res := fmt.compose(
        finalSign,
        finalExp,
        finalMan
      )

      // Exception flags are not implemented.
      io.flags := FloatFlags.zero
    }
  }
```

## 第五版：支持 exception flags

到了第五版，把 exception flags 的支持加上：

- invalid：输入出现了 SNaN，或者出现了正无穷加负无穷
- overflow：指数溢出到 infinity
- inexact：结果不精确（round 或者 sticky 非零），或者 overflow

比较特别的是，其余两种 exception flags 不可能算出来：

- divide_by_zero：加法当然不会出现除以零的情况
- underflow：underflow 的定义是 tiny 并且 inexact，对于浮点加法，如果结果是 subnormal，那么它一定是精确的，因为不可能出现比 subnormal 的 LSB 还小的数参与到加法当中来，所以不可能 tiny 和 inexact 同时成立，所以 overflow 总是不成立

有了这个推导了以后，浮点加法单元的 exception flags 计算比浮点乘法要简单的多：

```scala
      // Default every flag to zero; only the branches below raise one.
      io.flags := FloatFlags.zero

      // Select the final result from the special-value cases.  NaN has
      // priority, then infinity, then zero; otherwise use the finite path.
      // Every branch below assigns all three fields.
      // Widths: finalSign 1 bit, finalExp eBits, finalMan mBits.
      val finalSign = Wire(Bool())
      val finalExp = Wire(UInt(fmt.eBits.W))
      val finalMan = Wire(UInt(fmt.mBits.W))
      when(step1.isNaNA || step1.isNaNB) {
        // A or B is NaN: canonical qNaN.
        finalSign := false.B
        finalExp := fmt.expQNaN
        finalMan := fmt.manQNaN
        // A signaling NaN makes the operation invalid; a quiet NaN does not.
        io.flags.invalid := step1.isSNaNA || step1.isSNaNB
      }.elsewhen(step1.isInfA && step1.isInfB) {
        // A and B are both infinity: infinity if same sign, qNaN otherwise.
        when(step1.signA === step1.signB) {
          finalSign := step1.signA
          finalExp := fmt.expInf
          finalMan := fmt.manInf
        }.otherwise {
          finalSign := false.B
          finalExp := fmt.expQNaN
          finalMan := fmt.manQNaN
          // Adding opposite-signed infinities is invalid.
          io.flags.invalid := true.B
        }
      }.elsewhen(step1.isInfA) {
        // A is infinity, B is not: infinity with sign of A.
        finalSign := step1.signA
        finalExp := fmt.expInf
        finalMan := fmt.manInf
      }.elsewhen(step1.isInfB) {
        // B is infinity, A is not: infinity with sign of B.
        finalSign := step1.signB
        finalExp := fmt.expInf
        finalMan := fmt.manInf
      }.elsewhen(step1.isZeroA && step1.isZeroB) {
        // Both operands are zero: same-sign zeros keep their sign; opposite
        // signs produce +0, except under RDN where the result is -0.
        when(step1.signA === step1.signB) {
          finalSign := step1.signA
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }.otherwise {
          finalSign := io.roundingMode === RoundingMode.RDN
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }
      }.elsewhen(step1.isZeroA) {
        // A is zero, B is not: use B.
        finalSign := step1.signB
        finalExp := step1.expB
        finalMan := step1.manB
      }.elsewhen(step1.isZeroB) {
        // B is zero, A is not: use A.
        finalSign := step1.signA
        finalExp := step1.expA
        finalMan := step1.manA
      }.otherwise {
        // Both operands are finite non-zero.
        finalSign := step3.resSign
        finalExp := resExp
        finalMan := resManFinal

        // Overflow is always inexact; otherwise any discarded bit is.
        io.flags.overflow := step3.expAdj > fmt.eMax.S
        io.flags.inexact := step3.roundBitAfterShift ||
          step3.stickyBitAfterShift || io.flags.overflow
        // Underflow is not assigned: for addition it is always zero, as
        // explained in the class comment.
      }
```

到这里，通过五个版本的迭代，给出了一个符合 IEEE754 标准的浮点加法单元，支持所有类型的输入和输出，所有的 rounding mode 和 exception flag。接下来，就要开始优化时序了。

## 第六版：把加法也挪到 far path

在之前的设计里，far path 负责 expDiff >= 2 的情况，close path 负责 expDiff <= 1 的情况。但实际上，far path 对于 expDiff <= 1 但是求和的情况，也是可以支持的：照常右移实现对齐，只需要特判一下 subnormal + subnormal 的情况，此时只需要处理一下进位到最小的 normal 的情况，其余情况可以复用现有代码。

而 close path，如果只负责 expDiff <= 1 且做差的情况，就可以带来优化了：首先，由于是减法，所以不会出现进位；其次，close path 的 rounding 很简单，因为被舍去的位最多只有一位（即最高位的一位置不变的情况下），其他情况下都是精确的。这样，就可以把原来在第三步里，far 和 close 都做完之后，做结果的选择，再做 rounding，改成 far 和 close 分别做 rounding，最后再做结果的选择，此时 close 的 rounding 就可以大大简化，减少关键路径的延迟。

首先来看 far path 的改动，就是增加了 subnormal + subnormal 的特判，然后把原来第三步的 rounding 挪到了 far path 里面：

```scala
      // Both operands subnormal (and therefore expDiff = 0): the exact sum
      // has no hidden leading one.  If it reaches bit mBits the result is the
      // smallest normal; otherwise it is already a subnormal.  No rounding or
      // normalization is needed in either case.
      val bothSubnormal = step1.isSubnormalA && step1.isSubnormalB
      when(bothSubnormal) {
        resMan := sum(fmt.mBits - 1, 0)
        resExp := Mux(
          sum(fmt.mBits),
          (1 - fmt.bias).S, // smallest normal
          (-fmt.bias).S
        ) // subnormal
        roundBitAfterShift := false.B
        stickyBitAfterShift := false.B
      }

      // Decide whether to increment the truncated mantissa.  The increment is
      // one bit and may carry out of the mantissa.
      val increment = Common.roundingLogic(
        io.roundingMode,
        resSign,
        roundBitAfterShift,
        stickyBitAfterShift,
        resMan(0)
      )
      // resManAfterPlus: mBits+1.
      val resManAfterPlus = resMan +& increment

      // On mantissa carry, clear the mantissa and increment the exponent.
      // resManFinal: mBits.
      val carryAfterPlus = resManAfterPlus(fmt.mBits)
      val resManFinal =
        Mux(carryAfterPlus, 0.U(fmt.mBits.W), resManAfterPlus(fmt.mBits - 1, 0))

      // expAdj is the adjusted unbiased exponent, SInt(eBits+1).
      val expAdj =
        Mux(carryAfterPlus, resExp +& 1.S, resExp)
```

接着是 close path。首先，由于现在只有减法一种情况，就可以减少一个 Mux。其次，之前的做法是，先求 X-Y，如果结果是负的，再取反。这样比较慢，所以改成了同时计算 X-Y 和 Y-X，再根据 X-Y 的符号位决定用哪一个作为绝对值。。代码：

```scala
      // Align both mantissas to expY.  X is shifted left by expDiff (0 or 1),
      // so it can occupy mBits+2 bits; a signed value needs one more bit for
      // the sign.  Y fits in mBits+3 as a signed value.
      val manXSigned = Mux(
        step1.expDiff === 0.U,
        step1.manXActual,
        step1.manXActual << 1
      ).pad(fmt.mBits + 3).asSInt
      val manYSigned = step1.manYActual.pad(fmt.mBits + 3).asSInt

      // Compute both X-Y and Y-X, then keep the non-negative difference.
      // Close is subtraction only and |X<<expDiff - Y| < 2^(mBits+2), so the
      // magnitude fits in mBits+2 bits.  The signed differences still need
      // mBits+3 bits for their sign.
      val sumNegative = Wire(Bool())
      val sumAbsolute = Wire(UInt((fmt.mBits + 2).W))
      // Compute both differences and keep the non-negative one.  This avoids a
      // post-addition absolute-value step on the close path.
      val sum1 = manXSigned -& manYSigned
      val sum2 = manYSigned -& manXSigned
      when(sum1 < 0.S) {
        sumAbsolute := sum2.asUInt
        sumNegative := true.B
      }.otherwise {
        sumAbsolute := sum1.asUInt
        sumNegative := false.B
      }
```

接着，就是上面说的，少了一种进位的情况，然后只有一种情况需要做 rounding，其他情况都是精确的：

```scala
      when(sumIsZero) {
        resMan := 0.U
        // -bias makes step4's + bias produce exponent field 0.
        resExp := (-fmt.bias).S
        // result is exact
        roundBitAfterShift := 0.U
        stickyBitAfterShift := 0.U
      }.elsewhen(sumAbsolute(fmt.mBits + 1)) {
        // Leading one at mBits+1; shift right by one and keep bit 0 as round.
        val man = sumAbsolute(fmt.mBits, 1)
        // Use +& so the overflow bit is preserved.
        resExp := step1.expYActual +& 1.S

        // Consider potential rounding here
        roundBitAfterShift := sumAbsolute(0)
        stickyBitAfterShift := 0.U
        val increment = Common.roundingLogic(
          io.roundingMode,
          resSign,
          roundBitAfterShift,
          stickyBitAfterShift,
          man(0)
        )
        // It is impossible to overflow, because of subtraction.
        resMan := Mux(increment, man + 1.U, man)
      }.otherwise {
        // Leading one at mBits or below; normalize by shifting left.
        // Count leading zeros in the range [0, mBits].
        val leadingZeros = Wire(UInt(log2Ceil(fmt.mBits + 2).W))
        // Exact zero was handled above, so at least one bit is 1.
        leadingZeros := DontCare
        for (i <- 0 until (fmt.mBits + 1)) {
          when(sumAbsolute(i)) {
            leadingZeros := (fmt.mBits - i).U
          }
        }

        // leadingZeros is unsigned, so pad it before converting to signed.
        // -& keeps enough width for the underflow of a subnormal result.
        val expNorm = step1.expYActual -& leadingZeros
          .pad(log2Ceil(fmt.mBits + 2) + 1)
          .asSInt

        // Check if the result is in the subnormal range.
        val outputSubnormal = expNorm < fmt.eMin.S
        when(outputSubnormal) {
          // Subnormal result: shift to the subnormal quantum.  The exact sum
          // is already aligned to expY, so no round/sticky bits are needed.
          val leftShift = (step1.expYActual - fmt.eMin.S).asUInt
          resMan := (sumAbsolute << leftShift)(fmt.mBits - 1, 0)
          // -bias makes step4's + bias produce exponent field 0.
          resExp := (-fmt.bias).S
          // result is exact
          roundBitAfterShift := 0.U
          stickyBitAfterShift := 0.U
        }.otherwise {
          // Normal result: left-normalize the exact sum.  No bits are lost.
          resMan := (sumAbsolute << leadingZeros)(fmt.mBits - 1, 0)
          resExp := expNorm
          // result is exact
          roundBitAfterShift := 0.U
          stickyBitAfterShift := 0.U
        }
      }
```

这样，到了第三步里，不再需要做 rounding，直接从两个 path 选择结果即可：

```scala
  // Select the far/close result.
  val step3 = prefix("step3") {
    new {
      // Path-selection criteria:
      //   far:   expDiff >= 2, or any addition
      //   close: expDiff <= 1 and subtraction
      val useFar = step1.expDiff >= 2.U || !step1.subtract

      val resSign = Mux(useFar, step2_far.resSign, step2_close.resSign)

      // Select result man and exp.
      val resManFinal = Mux(useFar, step2_far.resManFinal, step2_close.resMan)
      val expAdj = Mux(useFar, step2_far.expAdj, step2_close.resExp)

      // Select round/sticky bit for inexact detection.
      val roundBitAfterShift = Mux(
        useFar,
        step2_far.roundBitAfterShift,
        step2_close.roundBitAfterShift
      )
      val stickyBitAfterShift = Mux(
        useFar,
        step2_far.stickyBitAfterShift,
        step2_close.stickyBitAfterShift
      )
    }
  }
```

## 第七版：小的时序优化

第七版在第六版上，做了两个小的时序优化：

首先，在判断输入是 subnormal 还是 normal 的时候，由于 zero 是后续单独处理的，而判断 subnormal 又需要同时检查 exp 和 man，这里可以改成只检查 exp，也就是 subnormal 或 zero 都当成 subnormal 来处理，优化时序的同时，结果也还是正确的：

```scala
      // Use isSubnormalOrZeroA instead of isSubnormalA has better timing: only need to check against exp, not man
      // Also useful when zero is not considered and subnormal must be detected, e.g. in far path.
      val isSubnormalOrZeroA = expA === 0.U
      val isSubnormalOrZeroB = expB === 0.U

      // Convert the biased exponent field to an unbiased exponent.
      // expAActual/expBActual are SInt(eBits), ranging over [eMin, eMax] =
      // [1 - bias, bias] for normal/subnormal inputs.  For fp32: 8 bits,
      // [-126, 127].
      val expAActual =
        Mux(isSubnormalOrZeroA, (1 - fmt.bias).S, expA.asSInt - fmt.bias.S)
      val expBActual =
        Mux(isSubnormalOrZeroB, (1 - fmt.bias).S, expB.asSInt - fmt.bias.S)

      // Restore the implicit leading one for normal inputs.  manAActual and
      // manBActual are mBits+1 bits wide; normal values have bit mBits set.
      val manAActual = Mux(isSubnormalOrZeroA, manA, manA + (1 << fmt.mBits).U)
      val manBActual = Mux(isSubnormalOrZeroB, manB, manB + (1 << fmt.mBits).U)

      // Use isSubnormalOrZeroA instead of isSubnormalA for better timing. Since
      // zero is handled separately, it is okay to do so.
      val bothSubnormal = step1.isSubnormalOrZeroA && step1.isSubnormalOrZeroB
```

其次，在 close path 里，expDiff <= 1，需要根据 expDiff 是 0 还是 1 决定 X 的尾数左移一位还是不动。之前的做法是，比较 expDiff 是否等于 0，但实际上，因为它只有两种可能，只比较最低位可以了：

```scala
      val manXSigned = Mux(
        step1.expDiff(
          0
        ) === 0.U, // since expDiff can only be 0 or 1, checking the LSB is enough
        step1.manXActual,
        step1.manXActual << 1
      ).pad(fmt.mBits + 3).asSInt
```

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。

