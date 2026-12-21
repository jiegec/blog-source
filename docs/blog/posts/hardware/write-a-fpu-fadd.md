---
layout: post
date: 2026-12-15
tags: [fp,fpu,ieee754,fadd,write-a-fpu]
draft: true
categories:
    - hardware
---

# 动手写一个 FPU（2）：浮点加法单元

## 前言

写完[浮点乘法](./write-a-fpu-fmul.md)，接下来看同样常见的浮点加法单元。

<!-- more -->

这一篇的目标是：实现一个符合 IEEE 754 标准的浮点加法单元。

同系列的三篇博客：

- [动手写一个 FPU（1）：浮点乘法单元](./write-a-fpu-fmul.md)
- [动手写一个 FPU（2）：浮点加法单元](./write-a-fpu-fadd.md)
- [动手写一个 FPU（3）：浮点除法单元](./write-a-fpu-fdiv.md)

## 浮点加法原理

先分析一下浮点加法要做什么。虽然叫浮点加法，但它也要处理减法：浮点数用符号位和绝对值表示，没法像整数补码那样把加法和减法统一起来，所以浮点加法器实际上既要支持浮点加法，也要支持浮点减法。

从最简单的情况开始：以 bf16 为例，两个正数相加，并且指数相同（expA = expB）：

```
  a.aaaaaaa x 2^expA
+ b.bbbbbbb x 2^expB
-------------------------------
 cc.ccccccc x 2^expA
```

相加后可能会进位（结果为 `1c.ccccccc`），也可能不进（结果为 `1.ccccccc`）。是否进位决定了尾数要不要右移一位，同时指数也要跟着调整。如果 expA 和 expB 不相等，不妨设 expA > expB，那么 A 必然是 normal（如果 A 是 subnormal，它的指数已经是最小的 eMin，不会比 B 还大），此时就要把 B 的尾数右移，让二者的指数一致：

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

代码：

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

### 浮点减法的分类

第三版要支持 subnormal，也要支持浮点减法，比如正数加负数。此时先考虑几种情况：

- normal + subnormal 的处理过程基本和 normal + normal 一样，只是 subnormal 的尾数不再补充开头的一
- subnormal + subnormal 或 subnormal - subnormal，这种情况下要看是否溢出到了 normal 范围，如果溢出了，那指数一定是 eMin，不会进位到更高的指数；如果没溢出，那么结果还是 subnormal
- normal - normal/subnormal，此时可能出现尾数的抵消，需要数出抵消后尾数的 leading zero，左移并重新 normalize

这里主要的麻烦在于，如何计算 rounding。对于浮点加法，rounding 只需要考虑被移出去的低位，再根据进位与否来调整，不需要真的把低位的求和算出来，时序比较友好；对于浮点减法，需要等减法算完之后，才知道 leading one 在哪，指数应该是多少，再去找哪里是 LSB，计算 round 和 sticky bit，这就比较复杂，时序上也不划算。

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

因此，两种情况下都能比较快地得到 rounding 所需的 round 和 sticky bit：指数差大时，只要看被移出去的低位和是否进位；指数差小时，被舍去的位很少甚至没有，可以直接算出精确的尾数。

如果要精确计算，就要把 X 的尾数左移，低位补零，对齐到 Y 的指数；expX 和 expY 的差值可能很大，需要补很多个零，加法器的宽度也会变得很宽。有了精确的和之后，再统计 leading zero、做 rounding，确实可行，但硬件开销很大，所以浮点加法器通常不这么做。低精度（比如 FP8）的点积单元倒是有理由这样做：指数位数少，又想尽量保证中间计算的精度，乘积又不止两个，没法区分 far 和 close 两种情况，只好把多个乘积都对齐到同一个指数上，再做精确求和。

这就是浮点加法单元常用的 dual path 设计。far path 处理指数之差较大的情况，此时不会出现大量尾数相消，结果的指数只有少数几种可能，rounding 也比较好做；close path（又称 near path）处理指数之差较小的情况，此时尾数可能大量相消，结果的指数有很多种可能，但被舍去的位很少，甚至没有，可以直接算出精确值。

### 输入处理

接下来看代码。首先处理输入的 normal 或 subnormal，恢复出指数和尾数：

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

### far path

接下来考虑 far path，也就是指数之差比较大（expDiff >= 2）的情况。此时让 Y 的尾数右移，使它的指数和 X 相等，然后进行加法或减法。为了实现减法，这里的做法是取 Y 的相反数，也就是取反加一，再右移，留下来的部分和 X 的尾数求和。这样既处理了加法又处理了减法，最高位的 1 有三种情况：加法进位、位置不变，或者减法后往右走了一位。为了应对这三种情况，这里额外引入了一个 guard bit：guard bit 是 1/2 LSB，round bit 是 1/4 LSB，sticky bit 是其余位的按位或。这三个 bit 来自 Y 对齐时被移出去的低位，最终的 round 和 sticky bit 都从它们推导出来。之所以要多引入一个 guard bit，是因为减法后最高位的 1 往右移了一位，需要往结果尾数里补回原来从 Y 移出来的一位：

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

其中 G 是 guard，即 Y 对齐后被舍去的最高位；R 是 round，即被舍去的次高位；S 是其余位的 sticky bit。根据 G、R、S，三种 case 分别可以得到最终用于 rounding 的 r（最终的 round bit）和 s（最终的 sticky bit），推导如下：

- Case 1，进位，那么 r 等于求和的 LSB，s 等于 G | R | S
- Case 2，最高位的 1 位置不变，那么 r 等于 G，s 等于 R | S
- Case 3，最高位的 1 往右移了一位，那么 G 要成为结果尾数的最低位，r 等于 R，s 等于 S

所以 guard bit 的用途，是让 case 3 在最高位的 1 往右移一位时，还能给结果尾数补回一位；此时最终的 round 和 sticky 分别由 R 和 S 给出。实际做 rounding 时，除了尾数自身的 LSB，额外需要的信息就只有这两位。

注意 GRS（guard/round/sticky）和 RS（round/sticky）的对应关系：最终要不要给尾数加一，除了要看 rounding mode、尾数自身的 LSB 和符号，被舍去位这一侧只需要 round 和 sticky 两位；但在浮点加法的场景里，最高位的 1 可能会右移一位，所以要先算出 GRS 这三位，才能在各种情况下都得到正确的 RS。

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

### close path

接下来是 close path，即 expDiff <= 1，那么 expDiff 只能是 0 或者 1。既然如此，让 X 的尾数不变（expDiff=0）或者左移一位（expDiff=1），然后和 Y 的尾数求和，这样就可以得到精确的尾数了。如果和是负数，那就再取反，得到它的绝对值。分类讨论绝对值的几种情况：

1. 绝对值恰好是零：结果就是零，按规则确定符号
2. 最高位的 1 进位或位置不变：这时比较容易找到结果的尾数，以及 round bit 和 sticky bit 对应哪些位
3. 出现了抵消：需要统计前导零的个数，把尾数左移，重新规格化

最后，再判断结果落在 normal 还是 subnormal 的指数范围；如果是 subnormal，左移的位数还要根据指数来算。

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

### 合并两条路径的结果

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

就这样，靠 far path 和 close path 的分类处理，以较小的硬件开销完成了计算。

## 第四版：支持 zero、infinity 和 NaN

第四版把最后缺失的 zero、infinity 和 NaN 支持补上，分为两部分：一是检测指数是否溢出。如果溢出了，要根据 rounding mode 和结果符号选择 infinity 或 maxFinite，所以需要扩展部分指数计算的位数，才能看出是否溢出；二是处理输入的几种特殊情况，给出相应的结果。过程和浮点乘法类似，这里就不赘述了，直接给出判断各特殊情况的代码：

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
- overflow：指数超出 eMax；即使最后 round 成了 maxFinite，也要设置
- inexact：结果不精确（round 或者 sticky 非零），或者 overflow

比较特别的是，其余两种 exception flags 不可能出现：

- divide_by_zero：加法当然不会出现除以零的情况
- underflow：underflow 的定义是 tiny 并且 inexact。对于浮点加法，如果结果是 subnormal，那么它一定是精确的：不可能出现比 subnormal 的 LSB 还小的数参与加法，所以 tiny 和 inexact 不可能同时成立，underflow 自然也不会被设置

有了这个推导以后，浮点加法单元的 exception flags 计算比浮点乘法要简单得多：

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

到这里，经过五个版本的迭代，得到了一个符合 IEEE 754 标准的浮点加法单元，支持所有类型的输入和输出，以及所有 rounding mode 和 exception flag。接下来开始优化时序。

## 第六版：把加法也挪到 far path

### 调整两条路径的职责

在之前的设计里，far path 负责 expDiff >= 2 的情况，close path 负责 expDiff <= 1 的情况。但实际上，far path 也能处理 expDiff <= 1 的加法：照常右移对齐即可，只要特判一下 subnormal + subnormal，处理进位到最小 normal 的情况，其余都能复用现有代码。

而 close path 如果只负责 expDiff <= 1 的减法，就可以带来优化：首先，减法不会产生进位；其次，close path 的 rounding 很简单，因为被舍去的位最多只有一位（最高位的 1 位置不变的情况下），其他情况都是精确的。这样，原来是 far 和 close 都做完、在第三步选完结果之后才做 rounding，现在可以改成 far 和 close 各自做 rounding，最后再选结果。close path 的 rounding 因此可以大大简化，关键路径也能缩短。

### far path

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

### close path

接着看 close path。首先，现在只有减法一种情况，可以减少一个 Mux。其次，之前是先求 X-Y，如果结果是负的再取反；这样比较慢，所以改成同时计算 X-Y 和 Y-X，再根据 X-Y 的符号位决定用哪一个作为绝对值。代码：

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

接着就是上面说的：少了一种进位，而且只有一种情况需要做 rounding，其他情况都是精确的：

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

### 合并两条路径的结果

这样第三步就不用再做 rounding，直接从两条 path 里选结果即可：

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

首先，在判断输入是 subnormal 还是 normal 的时候，由于 zero 是后续单独处理的，而判断 subnormal 又需要同时检查 exp 和 man，这里可以改成只检查 exp，也就是把 subnormal 和 zero 都当成 subnormal 来处理。这样既优化了时序，结果也仍然正确：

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

其次，在 close path 里，expDiff <= 1，需要根据 expDiff 是 0 还是 1 决定 X 的尾数左移一位还是不动。之前的做法是，比较 expDiff 是否等于 0，但实际上，因为它只有两种可能，只比较最低位就可以了：

```scala
      val manXSigned = Mux(
        step1.expDiff(
          0
        ) === 0.U, // since expDiff can only be 0 or 1, checking the LSB is enough
        step1.manXActual,
        step1.manXActual << 1
      ).pad(fmt.mBits + 3).asSInt
```

## 第八版：把移位挪到对 Y 取相反数之前

在 far path 里，之前的做法是：如果做减法，就让 Y 先取相反数再右移，也就是先取反加一，再移位。这个过程的关键路径比较长。其实可以把移位挪到取相反数之前，先右移再取相反数；但这样一来，guard、round、sticky 该怎么算就成了一个问题。

如果先取相反数再移位，guard/round/sticky 是在相反数的基础上取的；如果先移位，它们就是在原数上取的。所以就要看，取相反数（也就是取反加一）这个操作会怎样影响 guard/round/sticky。

假设 Y 的尾数最后几位是 abcdefg，其中 abc 是要留下来的，那么 guard bit 就是 d，round bit 就是 e，sticky bit 就是 f 或上 g。

接下来要取相反数，那就是先取反再加一，讨论一下各种情况：

1. f 和 g 都等于 0：原来的 sticky bit 是 0，取反后 f 和 g 都变成 1，加一时进位就会传到 round bit 这一位；所以更高位的 guard 和 round 是在取反的基础上再加进位，新的 sticky bit 还是 0
2. f 和 g 至少有一个是 1：原来的 sticky bit 是 1，取反后 f 和 g 至少有一个是 0，加一的进位不会传到 round bit；新的 sticky bit 一定是 1，guard 和 round 则只是单纯取反

为了把上面两种情况统一到一起，可以用这种方式来计算通解：把 abcdeS 当成一个整体，去取反和加一，再从结果里提取出要留下来的 abc 的部分、guard、round 和 sticky bit。其中 S 是原来的 sticky bit，也就是 f 或上 g。

验证一下上面说的两种情况：

1. f 和 g 都等于 0，那么 S 也等于 0，abcdeS 就是 abcde0。取反加一后，abcde 每一位都被取反，最低位的 0 取反后变成 1，加一产生的进位会一直传到 round，必要时继续进位到 guard；这和直接对原数取相反数的结果一致。例如 abcdefg 等于 0b0101000，取反加一后是 0b1011000，产生的进位从 sticky 传播到了 d 这一位，新的 sticky 还是 0；如果用 abcdeS 来计算，那就是 0b010100，取反加一得到 0b101100，两种算法结果一致
2. f 和 g 至少有一个等于 1，那么 S 等于 1，abcdeS 就是 abcde1。取反加一后，abcde 每一位取反，最低位仍然是 1；此时 guard 和 round 正好都是原来的取反，新的 sticky bit 还是 1，结果也正确；例如 abcdefg 等于 0b0101001，取反加一后是 0b1010111，sticky 等于 1；如果用 abcdeS 来计算，就是 0b010101，取反加一后，就是 0b101011，两种算法结果相同

于是通过这种方法，就可以把移位挪到对 Y 取相反数之前，缩短关键路径。

更进一步，还做了一个优化：之前计算 sticky bit 是逐位判断哪些位会参与 OR，这里换成直接用位运算把它们挑出来。如果移位的位数多到整个 Y 的尾数都被移出去，那就直接对 Y 本身 orR；如果移位的位数没有超过 Y 的尾数的宽度，就把 Y 的尾数左移若干位，再取最低的 mBits+1 位，这样就把要参与 sticky bit 的位留了下来，再进行一次 orR。另一种写法是把左移换成算出一个 mask，用 mask 与 Y 的尾数取 AND 再 orR，也可以。

下面就是这两个优化的相关代码，注释里也重新推导了这个过程：

```scala
      // Far-path Y alignment without pre-negating Y.
      //
      // Core idea: align Y as a fixed-point number first, then negate that
      // aligned value.  This works because guard/round/sticky completely
      // describe the discarded low bits as far as rounding is concerned, and
      // two's-complement negation of the aligned value keeps those bits
      // correct.
      //
      // Let d = expDiff, H = Y >> d, and R = Y mod 2^d.  The magnitude
      // aligned to X is the fixed-point value
      //
      //   A = H + R / 2^d.
      //
      // Addition uses A.  Subtraction uses -A, i.e. the two's-complement
      // negation of the same aligned fixed-point value.  Negating after
      // alignment is not the same as negating Y and then shifting, which is
      // why guard/round/sticky need a careful treatment.
      //
      // We keep only the top two bits of R plus an OR of the rest:
      //
      //   Y = ... a b c d e f g   (MSB ... LSB)
      //   d = 4
      //   H = abc
      //   guard = d, round = e, sticky = S = f | g
      //
      // The aligned addend is then represented as
      //
      //   C = Cat(H, guard, round, S) = Cat(abcde, S).
      //
      // For addition, C is the addend.  For subtraction, compute ~C + 1.
      //
      // Why S is enough for the negation:
      //
      //   S == 0: every discarded bit is 0.  Complementing C makes the low
      //   S bit 1, so the +1 propagates through it into round and, if needed,
      //   further left.  The carry gives the correct two's-complement result:
      //
      //     ~Cat(abcde, 0) + 1 = Cat(~(abcde) + 1, 0)
      //
      //   S == 1: at least one discarded bit is 1, so complementing C makes
      //   some bit below round 0.  The +1 stops there instead of reaching
      //   round.  Guard and round are simply complemented, and sticky stays 1:
      //
      //     ~Cat(abcde, 1) + 1 = Cat(~(abcde), 1)
      //
      // In both cases the low three bits of ~C + 1 are the correct
      // guard/round/sticky of -A, and the upper bits are the shifted negative
      // mantissa.  This is exactly the fixed-point negation of A, so no
      // separate subtractor for Y is needed.  It also holds when Y is shifted
      // out completely: S becomes the OR of all Y bits, and ~C + 1 produces
      // the all-ones representation of a tiny negative addend.

      val manXPad =
        step1.manXActual.pad(fmt.mBits + 2)
      val manYPad =
        Cat(step1.manYActual.pad(fmt.mBits + 2), 0.U(2.W))

      // Logical shift of the magnitude.  Bits 1 and 0 are guard and round.
      // The bits shifted out below them are not lost: they are OR-ed into
      // stickyBitOrig.  For expDiff == 0/1 (addition only) the two appended
      // zeros make guard/round come out as 0/0 or Y[0]/0.  If expDiff is
      // larger than the padded width, the shifted magnitude becomes zero.
      val manYAfterShift =
        manYPad >> step1.expDiff

      // OR of the Y bits below round before the shift; in the example above
      // this is f | g.  Lifting those bits to the top of the word with one
      // left shift avoids a comparison per bit.  For expDiff < 3 there are no
      // bits below round and the shift drops every bit.  When Y is shifted out
      // completely the amount is clamped to 0, so all Y bits are OR-ed.
      val stickyShift = Wire(UInt(log2Ceil(fmt.mBits + 4).W))
      stickyShift := Mux(
        step1.expDiff > (fmt.mBits + 3).U,
        0.U,
        (fmt.mBits + 3).U - step1.expDiff
      )
      val manYUpShifted = Wire(UInt((fmt.mBits + 1).W))
      manYUpShifted := (step1.manYActual << stickyShift)(fmt.mBits, 0)
      val stickyBitOrig = manYUpShifted.orR

      // Place sticky below guard/round, so one conditional negate handles all
      // three discarded bits together.  The low bits of manYCat are
      // [guard, round, sticky].
      val manYCat = Cat(manYAfterShift, stickyBitOrig)

      // Addition keeps the shifted magnitude.  Subtraction computes
      // ~manYCat + 1.  The +1 may carry into round, guard, or the high bits,
      // or may stop at sticky; in all cases the resulting low three bits are
      // the guard/round/sticky of the negative addend.
      val manYFinal =
        Mux(step1.subtract, ~manYCat, manYCat) + step1.subtract.asUInt

      // After the optional negation, bits 2, 1, and 0 are guard, round, and
      // sticky; the bits above them are the aligned mantissa.
      val guardBit = manYFinal(2)
      val roundBit = manYFinal(1)
      val stickyBit = manYFinal(0)

      // Drop the low three bits and add the aligned mantissa.  X and the
      // high part of Y both fit in mBits+2 bits, and their sum also fits,
      // including the carry into bit mBits+1.  The guard/round/sticky bits
      // stay in manYFinal for the rounding step below.
      val sum = manXPad + manYFinal(fmt.mBits + 4, 3)
```

## 第九版：把 rounding 移动到 Mux 之前

之前的 far path 要处理三种情况：进位、不进位，以及最高位的 1 右移一位。三种情况算完后先选结果，再做 rounding，延迟会比较高。为了优化时序，就把 rounding 逻辑复制三份，分别针对三种情况进行 rounding 和进位处理，然后再根据三种情况选择结果。由于三种情况互斥，可以用 Mux1H 代替一系列的 when/elsewhen/otherwise，实测能带来一定的时序改进。另外，判断三种情况用的是加法器的高位输出，而 rounding 用的是低位输出，这样 rounding 的延迟在一定程度上就可以被隐藏掉。

代码：

```scala
      // Fixed-bit far-path composition.  X is shifted left by 3 so the
      // three low bits of the sum hold guard/round/sticky.  manYFinal already
      // has the same low-bit layout and, for subtraction, its two's
      // complement.
      val manXAdder = Cat(0.U(1.W), step1.manXActual, 0.U(3.W))
      val adderResult = manXAdder + manYFinal

      // Classify the normalization by the top two bits of adderResult:
      //   case1: carry out; leading one at bit mBits+4, exponent expX + 1
      //   case2: leading one at bit mBits+3, exponent expX
      //   case3: cancellation; leading one at bit mBits+2, exponent expX - 1
      val case1 = adderResult(fmt.mBits + 4)
      val case2 = adderResult(fmt.mBits + 4, fmt.mBits + 3) === 1.U
      val case3 = adderResult(fmt.mBits + 4, fmt.mBits + 3) === 0.U

      // Mantissa candidates for case1/case2/case3, each laid out as
      // [hidden, mBits mantissa, round, sticky].
      val case1Man = Cat(
        adderResult(fmt.mBits + 4, 2),
        adderResult(1, 0).orR
      )
      val case2Man = Cat(
        adderResult(fmt.mBits + 3, 1),
        adderResult(0)
      )
      val case3Man = Cat(adderResult(fmt.mBits + 2, 0), 0.U(1.W))

      val resSign = step1.signX
      val expXWide = Wire(SInt((fmt.eBits + 1).W))
      expXWide := step1.expXActual
      // Round one normalization case and return its
      // (mantissa, exponent, roundBit, stickyBit) result.
      def roundCase(
          man: UInt,
          baseExp: SInt
      ): (UInt, SInt, Bool, Bool) = {
        val mantissa = man(fmt.mBits + 2, 3)
        val roundBit = man(2)
        val stickyBit = man(1) || man(0)
        val increment = Common.roundingLogic(
          io.roundingMode,
          resSign,
          roundBit,
          stickyBit,
          mantissa(0)
        )
        val carry = increment && mantissa.andR
        val roundedMan = mantissa + increment
        val roundedExp = baseExp + Mux(carry, 1.S, 0.S)
        (roundedMan, roundedExp, roundBit, stickyBit)
      }

      // Round all three normalization cases in parallel so rounding does not
      // wait for case selection.
      val (case1RoundedMan, case1Exp, case1Round, case1Sticky) =
        roundCase(case1Man, expXWide + 1.S)
      val (case2RoundedMan, case2Exp, case2Round, case2Sticky) =
        roundCase(case2Man, expXWide)
      val (case3RoundedMan, case3Exp, case3Round, case3Sticky) =
        roundCase(case3Man, expXWide - 1.S)

      val resManFinal = Wire(UInt(fmt.mBits.W))
      val expAdj = Wire(SInt((fmt.eBits + 1).W))
      // Round/sticky bits for the inexact flag; rounding has already been
      // applied above.
      val roundBitAfterShift = Wire(Bool())
      val stickyBitAfterShift = Wire(Bool())
      resManFinal := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1RoundedMan, case2RoundedMan, case3RoundedMan)
      )
      expAdj := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1Exp, case2Exp, case3Exp)
      )
      roundBitAfterShift := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1Round, case2Round, case3Round)
      )
      stickyBitAfterShift := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1Sticky, case2Sticky, case3Sticky)
      )
      // Both operands subnormal: the far path only sees this for addition,
      // and the exact sum has no hidden leading one.
      val bothSubnormal = step1.isSubnormalOrZeroA && step1.isSubnormalOrZeroB
      when(bothSubnormal) {
        resManFinal := adderResult(fmt.mBits + 2, 3)
        expAdj := Mux(
          adderResult(fmt.mBits + 3),
          (1 - fmt.bias).S,
          (-fmt.bias).S
        )
        roundBitAfterShift := false.B
        stickyBitAfterShift := false.B
      }
```

此外，这个版本也试了上面说的另一种 sticky bit 计算方法：根据移位的尾数算出 mask，把 mask 和 Y 的尾数取 AND 后再 orR。

代码：

```scala
      // OR of the Y bits below round before the shift; in the example above
      // this is f | g.  The mask keeps the low expDiff bits of the padded
      // magnitude, which leaves exactly the Y bits below the round position.
      // When expDiff reaches the padded width, the clamped shift selects the
      // whole magnitude and therefore all Y bits.
      val manYWidth = manYPad.getWidth
      val shiftExceedsWidth = step1.expDiff >= manYWidth.U
      val maskShift =
        Mux(shiftExceedsWidth, 0.U, manYWidth.U - step1.expDiff)
      val stickyMask = Mux(
        shiftExceedsWidth,
        Fill(manYWidth, 1.U),
        (~0.U(manYWidth.W) >> maskShift)
      )
      val stickyBitOrig = (manYPad & stickyMask).orR
```

## 第十版：让指数带有 bias，把 overflow 检测挪到各 case 当中

### 分析

在之前的代码里，先把指数的 bias 去掉，最后计算完再把 bias 加回来，一来一回多花了一些逻辑。但如果简单地把所有指数都带上 bias，会出现新的时序问题：指数不带 bias 的时候，判断溢出就是看 exp 是否大于 bias，而 bias 是 2^(eBits-1)-1，比较起来很容易，只需要看 eBits 这一位是不是 1。指数带上 bias 之后，就要看 exp 是否大于 2*bias，也就是 2^eBits-2；这相当于判断 exp 的 eBits+1 这一位是不是 1，或者 eBits 位全一（2^eBits-1），更费劲一些。一来一回，可能反而得不偿失。

为了解决这个问题，还是用之前的思路：既然有 far path 和 close path，每个 path 里又分多个 case，那就对每个 case 分别判断 overflow，最后再选结果；这些判断可以和其他计算并行，延迟就能被隐藏。而且有些 case 根本不可能溢出，还能再简化。

### 直接存储带 bias 的指数

这就是第十版的改动，首先，直接存带 bias 的指数：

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

      // Use isSubnormalOrZeroA instead of isSubnormalA has better timing: only need to check against exp, not man
      // Also useful when zero is not considered and subnormal must be detected, e.g. in far path.
      val isSubnormalOrZeroA = expA === 0.U
      val isSubnormalOrZeroB = expB === 0.U

      // Restore the implicit leading one for normal inputs.  manAActual and
      // manBActual are mBits+1 bits wide; normal values have bit mBits set.
      val manAActual = Mux(isSubnormalOrZeroA, manA, manA + (1 << fmt.mBits).U)
      val manBActual = Mux(isSubnormalOrZeroB, manB, manB + (1 << fmt.mBits).U)

      // Sort A and B by exponent field: A becomes X on ties.  Zero/subnormal
      // fields are mapped to 1 (biased eMin) before the comparison and the
      // difference, so expDiff is the true exponent difference even at the
      // subnormal/min-normal boundary.
      val signX = Wire(UInt(1.W))
      val manXActual = Wire(UInt((fmt.mBits + 1).W))
      val signY = Wire(UInt(1.W))
      val manYActual = Wire(UInt((fmt.mBits + 1).W))
      val expDiff = Wire(UInt(fmt.eBits.W))
      val expXBiased = Wire(UInt(fmt.eBits.W))
      val expYBiased = Wire(UInt(fmt.eBits.W))
      val expAField = Mux(isSubnormalOrZeroA, 1.U, expA)
      val expBField = Mux(isSubnormalOrZeroB, 1.U, expB)
      val expDiffSigned =
        expAField.pad(fmt.eBits + 1).asSInt -
          expBField.pad(fmt.eBits + 1).asSInt
      val bLarger = expDiffSigned < 0.S
      when(bLarger) {
        // B has the larger exponent.
        signX := signB
        manXActual := manBActual
        signY := signA
        manYActual := manAActual
        expXBiased := expBField
        expYBiased := expAField
        expDiff := (-expDiffSigned).asUInt(fmt.eBits - 1, 0)
      }.otherwise {
        // A has the larger or equal exponent.
        signX := signA
        manXActual := manAActual
        signY := signB
        manYActual := manBActual
        expXBiased := expAField
        expYBiased := expBField
        expDiff := expDiffSigned.asUInt(fmt.eBits - 1, 0)
      }

      // Different signs mean that the mantissas are subtracted.
      val subtract = signA =/= signB
    }
  }
```

### far path 分情况检测 overflow

在 far path 里，对三个 case 分别判断 overflow：

```scala
      expXWide := step1.expXBiased.pad(fmt.eBits + 1).asSInt
      // Biased exponent fields of infinity and of the largest finite exponent.
      // Overflow is detected from the pre-round exponent and the separate
      // rounding carry, before a normalization case is selected.
      val infExp = fmt.expInf.pad(fmt.eBits + 1).asSInt
      val maxFiniteExp = fmt.expMaxFinite.pad(fmt.eBits + 1).asSInt
      // Round one normalization case and return its
      // (mantissa, exponent, roundBit, stickyBit, overflow) result.
      def roundCase(
          man: UInt,
          baseExp: SInt
      ): (UInt, SInt, Bool, Bool, Bool) = {
        val mantissa = man(fmt.mBits + 2, 3)
        val roundBit = man(2)
        val stickyBit = man(1) || man(0)
        val increment = Common.roundingLogic(
          io.roundingMode,
          resSign,
          roundBit,
          stickyBit,
          mantissa(0)
        )
        val carry = increment && mantissa.andR
        val roundedMan = mantissa + increment
        val roundedExp = baseExp + Mux(carry, 1.S, 0.S)
        val caseOverflow =
          baseExp === infExp || (carry && baseExp === maxFiniteExp)
        (roundedMan, roundedExp, roundBit, stickyBit, caseOverflow)
      }

      // Round all three normalization cases in parallel so rounding does not
      // wait for case selection.
      val (
        case1RoundedMan,
        case1Exp,
        case1Round,
        case1Sticky,
        case1Overflow
      ) =
        roundCase(case1Man, expXWide + 1.S)
      val (
        case2RoundedMan,
        case2Exp,
        case2Round,
        case2Sticky,
        case2Overflow
      ) =
        roundCase(case2Man, expXWide)
      val (
        case3RoundedMan,
        case3Exp,
        case3Round,
        case3Sticky,
        case3Overflow
      ) =
        roundCase(case3Man, expXWide - 1.S)

      val resManFinal = Wire(UInt(fmt.mBits.W))
      val expAdj = Wire(SInt((fmt.eBits + 1).W))
      val overflow = Wire(Bool())
      // Round/sticky bits for the inexact flag; rounding has already been
      // applied above.
      val roundBitAfterShift = Wire(Bool())
      val stickyBitAfterShift = Wire(Bool())
      resManFinal := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1RoundedMan, case2RoundedMan, case3RoundedMan)
      )
      expAdj := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1Exp, case2Exp, case3Exp)
      )
      roundBitAfterShift := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1Round, case2Round, case3Round)
      )
      stickyBitAfterShift := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1Sticky, case2Sticky, case3Sticky)
      )
      overflow := Mux1H(
        Seq(case1, case2, case3),
        Seq(case1Overflow, case2Overflow, case3Overflow)
      )
```

### close path

close path 里只有减法，不可能出现 overflow，所以 overflow 只可能来自 far path：

```scala
      // The close path is subtraction and cannot overflow.
      val overflow = Mux(useFar, step2_far.overflow, false.B)
```

这样就进一步优化了时序。

## 第十一版：用 injection bit 来实现 rounding

在之前的代码里，为了做 rounding，要先从被舍去的位算出 round 和 sticky bit，再根据 rounding mode 决定是否给尾数加一。这个加一在关键路径上，延迟比较高，有没有办法避开它呢？

回想一下，要把一个数四舍五入到整数该怎么做：给它加上 0.5，再向下取整。原来小数部分小于 0.5 就舍去，等于或超过 0.5 就进一。二进制浮点能不能也这样做呢？

答案是可以的。把尾数和 round、sticky 拼在一起，再加上一个数；加多少要看具体情况：

- 对于 round toward positive：正数时，给 Cat(man, round, sticky) 加上 0b11，再去掉和的最低两位。只要 round 或 sticky 至少有一个 1，就会进位；如果两者都是 0，加了 0b11 也不会进位，man 不变。负数时加 0b00，无论 round 和 sticky 是什么都舍去
- 对于 round toward negative：和 round toward positive 类似，只是负数时加 0b11，正数时加 0b00
- 对于 round toward zero：加 0b00，舍去 round 和 sticky
- 对于 round to nearest, ties away（四舍五入）：加 0b10。round 是 0 时不会进位，round 是 1 时就会进位
- 对于 round to nearest, ties to even：同样加 0b10，但还要保证 tie 时取偶。分两种情况：如果 man 的最低位是 0 且刚好是 tie（round = 1 且 sticky = 0），加 0b10 会产生进位，但这个进位不会传播到更高位，把最低位强制设成 0 即可；如果 man 的最低位是 1 且出现 tie，加 0b10 产生的进位会使 man 变成偶数。所以只要先加 0b10，再在 tie 的情况下把 man 的最低位强制设为 0

接下来看代码改动。首先是 far path：它保留的是 guard、round 和 sticky 三位，原理和上面一样，只不过加的数改成了对应的 0b111 和 0b100：

```scala
      // Rounding injection constant in the candidate's low G/R/S bits.
      // Nearest modes inject half an LSB at G, directed modes inject at G and
      // every lower sticky position when the sign matches the direction, and
      // truncation injects zero.
      val injection = Wire(UInt(3.W))
      injection := 0.U
      when(
        io.roundingMode === RoundingMode.RNE ||
          io.roundingMode === RoundingMode.RNA
      ) {
        injection := 4.U
      }.elsewhen(io.roundingMode === RoundingMode.RUP) {
        when(resSign === 0.U) {
          injection := 7.U
        }
      }.elsewhen(io.roundingMode === RoundingMode.RDN) {
        when(resSign === 1.U) {
          injection := 7.U
        }
      }
```

于是 rounding 就变成直接在 man 上加 injection，再特殊处理一下 RNE 的 tie：

```scala
        val roundBit = man(2)
        val stickyBit = man(1) || man(0)
        val roundedWide = man +& injection
        val roundedBase = roundedWide(fmt.mBits + 2, 3)
        val roundedMan = Mux(
          io.roundingMode === RoundingMode.RNE &&
            roundedWide(2, 0) === 0.U,
          Cat(roundedBase(fmt.mBits - 1, 1), 0.U(1.W)),
          roundedBase
        )
        val carry = roundedWide(fmt.mBits + 4)
```

另一边，close path 就更简单了：它只有 round bit，sticky bit 总是零，那么 injection 就只能是 0 或者 1：

```scala
      // The close path's single rounding case has one guard bit and no lower
      // sticky positions, so injection is a single bit at that guard bit.
      val closeInjection = Wire(Bool())
      closeInjection := false.B
      when(
        io.roundingMode === RoundingMode.RNE ||
          io.roundingMode === RoundingMode.RNA
      ) {
        closeInjection := true.B
      }.elsewhen(io.roundingMode === RoundingMode.RUP) {
        when(resSign === 0.U) {
          closeInjection := true.B
        }
      }.elsewhen(io.roundingMode === RoundingMode.RDN) {
        when(resSign === 1.U) {
          closeInjection := true.B
        }
      }
```

这样，就可以进一步优化 rounding 的时序。

其实，这个优化也可以用于浮点乘法；但因为有 tininess after rounding 的问题，实现起来可能比较复杂，所以我没在浮点乘法里做。浮点加法没有这个问题，实现起来就简单多了。

## 性能评估

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) TT、2GHz 目标下，评估了各版本在不同浮点格式下的面积和延迟（纯组合逻辑，不考虑 pipeline）：

|                   | V5   | V6   | V7   | V8   | V9   | V10  | V11  |
|-------------------|------|------|------|------|------|------|------|
| bf16 Latency (ns) | 0.75 | 0.69 | 0.68 | 0.69 | 0.64 | 0.55 | 0.55 |
| bf16 Area (um^2)  | 147  | 143  | 143  | 135  | 143  | 142  | 128  |
| fp16 Latency (ns) | 0.72 | 0.68 | 0.68 | 0.68 | 0.65 | 0.59 | 0.58 |
| fp16 Area (um^2)  | 149  | 151  | 146  | 134  | 154  | 155  | 146  |
| tf32 Latency (ns) | 0.79 | 0.76 | 0.70 | 0.73 | 0.69 | 0.62 | 0.60 |
| tf32 Area (um^2)  | 169  | 173  | 167  | 150  | 174  | 173  | 165  |
| fp32 Latency (ns) | 0.98 | 0.86 | 0.81 | 0.80 | 0.78 | 0.73 | 0.72 |
| fp32 Area (um^2)  | 303  | 317  | 295  | 274  | 317  | 331  | 289  |

能看出来，在功能一致的前提下，V5 到 V11 的延迟整体还是在下降，有时也会付出一定的面积代价，甚至一些格式下还可能出现延迟的反弹。不同格式下，各版本面积和延迟的变化也不太一样，还有优化空间。当然，这只是当前设定（工艺库、频率）下的结论；换个工艺库，结论可能就完全不同。这里主要展示优化延迟的思路。

实际上，这里还没有做 leading zero anticipation，也就是在 close path，直接根据两个尾数预测结果的 leading zero count，这也是一个常见的浮点加法单元的优化。

## 小结

到这里，这篇《动手写一个 FPU（2）》就结束了。经过十一个版本的迭代，写出了一个符合 IEEE 754 标准的浮点加法单元。浮点加法的难点主要在于 dual path 的设计，以及分别针对 far path 和 close path 优化时要做的各种取舍。希望这篇博客能帮你弄明白计算机里的浮点运算到底是怎么实现的。

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了上述文档。

