---
layout: post
date: 2026-12-18
tags: [fp,fpu,ieee754,fdiv]
draft: true
categories:
    - hardware
---

# 动手写一个 FPU（3）：浮点除法单元

## 前言

写完[浮点乘法](./write-a-fpu-fmul.md)和[浮点加法](./write-a-fpu-fdiv.md)，接下来实现一个浮点除法单元。

<!-- more -->

这一篇的目标是：实现一个符合 IEEE 754 标准的浮点除法单元。

## 浮点除法原理

浮点除法的原理并不复杂，基本思想就是对两个数的尾数进行列竖式除法。在十进制里，做除法的过程大概就是，维护一个当前的余数，初始情况余数就是被除数，每轮找一个最大的十以内的系数，除数乘以这个系数再乘以十的幂，小于被除数的最高几位，那么这个系数就在商里面，然后做差得到新的余数，一直这样做下去：

```
     146
   -----
7 / 1024
     700
    ----
     324
     280
     ---
      44
      42
      --
       2
```

浮点除法也是类似的，只不过是在二进制上对两个小数进行除法。而且，对于 normal 数，除数和被除数的最高位都是 1，自然就对齐了，不像整数那样要找从哪一位开始除，可以转化为两个整数除法，得到浮点的问题；在二进制下，每一位也只有零和一两种可能，所以需要尝试的可能也就只有两种。如果是 subnormal，那就先 normalize 一下，就可以当成 normal 来进行处理了。下面给一个二进制浮点除法的例子，展示的是 1.375（二进制下 1.011）除以 1.125（二进制下 1.001）的过程：

```
          1.0011
       ----------
1001 / 1011
       1001
        -----
         10000
          1001
         -----
           1110
           1001
           ----
             11
```

所以在硬件上实现的一种方法，就是所谓的恢复余数除法：先试试余数减除数，如果是非负数，那就把 1 上到商里面，然后新的余数就是余数减去除数；如果是负数，那就把 0 上到商里面，余数不变。接着，余数乘以二，进入下一轮。经过多轮的计算，就可以把商的每一位算出来。

## 第一版：支持正 normal 数的除法，实现 round toward zero

接下来实现第一版的浮点除法单元，首先还是解析浮点数，恢复原始的 exp 和带隐含一的 man：

```scala
  val step1 = prefix("step1") {
    new {
      // Extract the sign, biased exponent, and fraction fields.
      val (signA, expA, manA) = fmt.decompose(io.a)
      val (signB, expB, manB) = fmt.decompose(io.b)

      // Convert the biased exponents to unbiased exponents. For normal
      // inputs, expAActual/expBActual are SInt(eBits) values in
      // [1 - bias, bias]; for fp32 this is [-126, 127].
      val expAActual = expA.asSInt - fmt.bias.S
      val expBActual = expB.asSInt - fmt.bias.S

      // Restore the implicit leading one. The resulting significands are
      // mBits + 1 bits wide and lie in [2^mBits, 2^(mBits + 1)).
      val manAActual = manA + (1 << fmt.mBits).U
      val manBActual = manB + (1 << fmt.mBits).U
    }
  }
```

接下来就看在硬件上怎么实现恢复余数的除法。第一步里，已经得到了 mBits+1 位数的被除数 manAActual 和 manBActual。接下来，看看怎么得出商的每一位：

1. 首先来看最高位：如果 manAActual >= manBActual，那么商的最高位就是 1，然后余数是 manAActual - manBActual，因为最高位的 1 抵消，只有 mBits 位的有效数字；如果 manAActual < manBActual，那么商的最高位就是 0，余数是 manAActual，此时需要保留完整的 mBits+1 位的有效数字；把 mBits+1 位的余数记为 manAIter(0)
2. 从第二轮开始，在比较之前，还得把上一轮留下来的余数乘以二，因为目前的这一位商，相比上一轮的商，在权重上只有原来的二分之一，相应的，就是余数翻倍。所以从第二轮开始，要比较的是上一轮的余数 manAIter(i) << 1 与 manBActual 的大小：如果前者大于或等于后者，那么商的这一位是 1，新的余数是 (manAIter(i) << 1) - manBActual；否则，商的这一位是 0，新的余数是 manAIter(i) << 1

为啥要把第一轮和后续区分开？其实就是因为，第一轮的余数可能会比 B 更大，而之后每轮的余数都比 B 更小，那么左移以后减去 manBActual，能保证还是 mBits+1 的位宽。

这样多伦下来，就可以得到商的每一位。由于结果也需要 mBits+1 位的有效数字，至少也需要 mBits+1 轮，给出 mBits+1 位的商。但是，在 manAActual < manBActual 的情况下，会出现商的最高位是 0 的情况，比如 `1.01 / 1.10 = 0.xx`，但可以保证的是，这种情况下第二轮的商肯定是 1，因为 manAActual 乘二以后，肯定会比 manBActual 更大。此时，商就要重新 normalize，因此需要多循环一轮，一共是 mBits+2 轮，得到 mBits+2 位的商。

对应到代码上：

```scala
  val step2 = prefix("step2") {
    new {
      // Restoring division of the (mBits + 1)-bit significands A and B.
      // Generate mBits + 2 quotient bits: q0 is the integer bit and the
      // remaining mBits + 1 bits are fractional bits. After the first
      // step, manAIter holds a remainder r with 0 <= r < B, so r fits in
      // mBits + 1 bits.
      val manAIter = Wire(Vec(fmt.mBits + 3, UInt((fmt.mBits + 1).W)))
      val resIter = Wire(Vec(fmt.mBits + 2, Bool()))
      // First quotient bit: q0 = (A >= B), with remainder A - q0 * B.
      manAIter(0) := step1.manAActual
      when(manAIter(0) >= step1.manBActual) {
        resIter(0) := true.B
        manAIter(1) := manAIter(0) - step1.manBActual
      }.otherwise {
        resIter(0) := false.B
        manAIter(1) := manAIter(0)
      }
      for (i <- 1 until (fmt.mBits + 2)) {
        // Compare 2 * r with B. The shift is performed only in the
        // comparison and subtraction expressions, so the stored
        // remainder stays in [0, B) and needs no extra bit.
        when((manAIter(i) << 1) >= step1.manBActual) {
          resIter(i) := true.B
          manAIter(i + 1) := (manAIter(i) << 1) - step1.manBActual
        }.otherwise {
          resIter(i) := false.B
          manAIter(i + 1) := manAIter(i) << 1
        }
      }

      // Concatenate the quotient bits q0..q(mBits + 1), with q0 as the MSB.
      val resMan = Cat(resIter)
    }
  }
```

有了商的每一位以后，就根据 MSB 是 1 还是 0 来判断，尾数截取哪一段，然后指数在 expA-expB 的基础上，还是否要减去一：

```scala
  val step3 = prefix("step3") {
    new {
      // Normalize the quotient into [1, 2). When A >= B, q0 is 1 and the
      // quotient lies in [1, 2). When A < B, q0 is 0, q1 is always 1,
      // and the quotient lies in (1/2, 1); drop q1 and decrement the
      // exponent by one.
      val msb = step2.resMan(fmt.mBits + 1)
      // step2.resMan is q0..q(mBits + 1). The normalized mantissa is
      // q1..q(mBits + 1) when q0 == 1, or q2..q(mBits + 1) otherwise.
      val resMan = Mux(
        msb,
        step2.resMan(fmt.mBits, 1),
        step2.resMan(fmt.mBits - 1, 0)
      )
      // The quotient exponent before normalization is expA - expB.
      val expDiff = step1.expAActual -& step1.expBActual
      // expAdj is the adjusted unbiased exponent, SInt(eBits). It is
      // allowed to wrap when the result is outside the supported range.
      val expAdj = Mux(msb, expDiff, expDiff -& 1.S)
    }
  }
```

最后，把结果写回浮点数：

```scala
  val step4 = prefix("step4") {
    new {
      // Add the bias and pack the result. Within the supported domain,
      // the biased exponent lies in [1, 2 * bias] (fp32: [1, 254]).
      val resExp = step3.expAdj + fmt.bias.S

      // The result is always positive.
      val resSign = false.B
      io.res := fmt.compose(
        resSign,
        // Keep the low eBits bits of the exponent; an out-of-range
        // exponent wraps and is outside the supported domain.
        resExp.asUInt(fmt.eBits - 1, 0),
        step3.resMan
      )

      // Exception flags are not implemented.
      io.flags := FloatFlags.zero
    }
  }
```

## 第二版：支持负数，实现五种 rounding mode

第二版在第一版的基础上，支持负数，其实也很简单，就增加一个符号的异或。那么，怎么实现五种 rounding mode 呢？

回想一下，在浮点乘法和加法里，为了实现 rounding mode，维护了被舍去的 round bit 和 sticky bit，其中 round bit 是结果的 1/2 LSB，sticky bit 是更低位的 orR。

其中 round bit 比较好办，再多算一轮，就可以算出来商里的 round bit。sticky bit 怎么办，因为按照定义，它是更低位的 orR，但它的位数是无限的，怎么 orR 呢？

这里就要回归 sticky bit 的原始目的：它是用来判断，被舍去的部分是否等于零，是否恰好是 1/2。而在除法里，想要判断被舍去的部分是否等于零，那就直接看余数是否等于零就好了。如果余数不等于零，随着多次的乘以二，一定会在某一位上得到商为一，那么 orR 就会是 1；反过来，如果 orR 是零，只有一种可能，就是余数总是零，无论怎么乘以二都不变。

首先来看符号的处理，很简单：

```scala
      // Result sign.
      val resSign = signA ^ signB
```

接着，在恢复余数除法部分，只需要再多算一轮，一共 mBits+3 轮，就可以把 round bit 和 sticky bit 算出来：

```scala
  val step2 = prefix("step2") {
    new {
      // Restoring division of the (mBits + 1)-bit significands A and B.
      // Generate mBits + 3 quotient bits: q0 is the integer bit,
      // q1..q(mBits + 1) are the fractional bits, and q(mBits + 2) is
      // the extra round bit needed when q0 == 0. After each iteration,
      // manAIter holds the remainder r with 0 <= r < B, which fits in
      // mBits + 1 bits.
      val manAIter = Wire(Vec(fmt.mBits + 4, UInt((fmt.mBits + 1).W)))
      val resIter = Wire(Vec(fmt.mBits + 3, Bool()))
      // First quotient bit: q0 = (A >= B), with remainder A - q0 * B.
      manAIter(0) := step1.manAActual
      when(manAIter(0) >= step1.manBActual) {
        resIter(0) := true.B
        manAIter(1) := manAIter(0) - step1.manBActual
      }.otherwise {
        resIter(0) := false.B
        manAIter(1) := manAIter(0)
      }
      for (i <- 1 until (fmt.mBits + 3)) {
        // Compare 2 * r with B. The shift is performed only in the
        // comparison and subtraction expressions, so the stored
        // remainder stays in [0, B) and needs no extra bit.
        when((manAIter(i) << 1) >= step1.manBActual) {
          resIter(i) := true.B
          manAIter(i + 1) := (manAIter(i) << 1) - step1.manBActual
        }.otherwise {
          resIter(i) := false.B
          manAIter(i + 1) := manAIter(i) << 1
        }
      }

      // Concatenate all quotient bits q0..q(mBits + 2), with q0 as the MSB.
      val resMan = Cat(resIter)
    }
  }
```

第三步相应改了一下取哪些 bit，这里就不列出来了。第四步，就是复用已有的 rounding logic，计算是否加一：

```scala
  val step5 = prefix("step5") {
    new {
      // Decide whether to increment the truncated mantissa. The increment can
      // carry into the exponent.
      val increment = Common.roundingLogic(
        io.roundingMode,
        step1.resSign,
        step4.roundBit,
        step4.stickyBit,
        step3.resMan(0)
      )
    }
  }
```

最后，就和之前浮点乘法、浮点加法那样，位数加一，处理溢出的情况：

```scala
  val step6 = prefix("step6") {
    new {
      // Add the rounding increment; it may carry out of the mantissa
      // (e.g. 11...11 + 1 = 10...00). Use +& for the extra carry bit.
      // resManAfterPlus: mBits + 1 bits; carryAfterPlus is bit mBits.
      val resManAfterPlus =
        Mux(
          step5.increment,
          step3.resMan +& 1.U,
          step3.resMan
        )
      val carryAfterPlus = resManAfterPlus(fmt.mBits)

      // On carry, increment the exponent and clear the mantissa.
      val expDivAdjAfterPlus =
        Mux(
          carryAfterPlus,
          step3.expAdj + 1.S,
          step3.expAdj
        )
      val resManFinal =
        Mux(carryAfterPlus, 0.U, resManAfterPlus(fmt.mBits - 1, 0))

      // Add the bias and pack the result. Within the supported domain,
      // the biased exponent lies in [1, 2 * bias] (fp32: [1, 254]).
      val resExp = expDivAdjAfterPlus + fmt.bias.S

      io.res := fmt.compose(
        step1.resSign,
        // Keep the low eBits bits of the exponent; an out-of-range
        // exponent wraps and is outside the supported domain.
        resExp.asUInt(fmt.eBits - 1, 0),
        resManFinal
      )

      // Exception flags are not implemented.
      io.flags := FloatFlags.zero
    }
  }
```

## 第三版：支持 subnormal 输入和输出

第三版在第二版的基础上，增加 subnormal 输入的输出支持。对于 subnormal 输入，就先通过左移进行 normalize：

```scala
  val step1 = prefix("step1") {
    new {
      // Extract the sign, biased exponent, and fraction fields.
      val (signA, expA, manA) = fmt.decompose(io.a)
      val (signB, expB, manB) = fmt.decompose(io.b)

      // Classify the operands. Only the subnormal flags are used for now.
      val (isZeroA, isSubnormalA, isInfA, isNaNA, isQNaNA, isSNaNA) =
        fmt.classify(expA, manA)
      val (isZeroB, isSubnormalB, isInfB, isNaNB, isQNaNB, isSNaNB) =
        fmt.classify(expB, manB)

      // Convert the exponent field to an unbiased exponent. Subnormals use
      // eMin = 1 - bias.
      // expAUnbiased/expBUnbiased: SInt(eBits); normal inputs use
      // [eMin, eMax].
      val expAUnbiased =
        Mux(
          isSubnormalA,
          1.S(fmt.eBits.W) - fmt.bias.S,
          expA.asSInt - fmt.bias.S
        )
      val expBUnbiased =
        Mux(
          isSubnormalB,
          1.S(fmt.eBits.W) - fmt.bias.S,
          expB.asSInt - fmt.bias.S
        )

      // Normalize a subnormal mantissa: shift it left until its highest set
      // bit reaches bit mBits. manLeftShift has log2Ceil(mBits + 1) bits;
      // the logic assigns 0..mBits (fp32: 5 bits, values 0..23).
      def normalizeSubnormal(man: UInt, exp: SInt): (UInt, SInt) = {
        val manLeftShift = WireInit(0.U(log2Ceil(fmt.mBits + 1).W))
        for (i <- 0 until fmt.mBits) {
          when(man(i) === 1.U) {
            // Later assignments win, so the highest set bit determines the
            // shift. Bit i moves to bit mBits after shifting by mBits - i.
            manLeftShift := (fmt.mBits - i).U
          }
        }

        // Normalize the mantissa and adjust the exponent.
        // resMan: mBits + 1; resExp: SInt(eBits + 1), range
        // [eMin - mBits, eMin].
        val resMan = (man << manLeftShift)(fmt.mBits, 0)
        // The smallest fp32 subnormal is 1 - bias - mBits = -149, which fits
        // eBits + 1 signed bits. Zero-extend to eBits + 1 bits first, so the
        // subtraction itself cannot overflow.
        val resExp = exp - manLeftShift.pad(fmt.eBits + 1).asSInt
        (resMan, resExp)
      }

      val (manANormal, expANormal) = normalizeSubnormal(manA, expAUnbiased)
      val (manBNormal, expBNormal) = normalizeSubnormal(manB, expBUnbiased)

      // Use the normalized subnormal mantissa, or restore the implicit leading
      // one for normal inputs. manAActual/manBActual are mBits + 1 bits.
      // expAActual/expBActual are SInt(eBits + 1); normal inputs are in
      // [eMin, eMax], subnormals in [eMin - mBits, eMin].
      val manAActual =
        Mux(isSubnormalA, manANormal, manA + (1 << fmt.mBits).U)
      val expAActual = Mux(isSubnormalA, expANormal, expAUnbiased)
      val manBActual =
        Mux(isSubnormalB, manBNormal, manB + (1 << fmt.mBits).U)
      val expBActual = Mux(isSubnormalB, expBNormal, expBUnbiased)

      // Result sign.
      val resSign = signA ^ signB
    }
  }
```

对于 subnormal 输出，判断它的 exp 范围，计算出所需的右移位数，然后更新 round bit 和 sticky bit：

```scala
      // If the exact quotient is below the normal range, shift the mantissa
      // right to align it to the subnormal quantum and derive new
      // round/sticky bits.
      //
      // rightShift = eMin - expAdj. Since expAdj can be as low as
      // eMin - mBits - eMax - 1, all mantissa bits may be shifted out.
      // resManAfterShift: mBits; expDivAdjAfterShift: SInt(eBits + 2).
      val resManAfterShift = Wire(UInt(fmt.mBits.W))
      val expDivAdjAfterShift = Wire(SInt((fmt.eBits + 2).W))
      val roundBitAfterShift = Wire(Bool())
      val stickyBitAfterShift = Wire(Bool())

      // True when the exact quotient is below 2^eMin. Rounding may still
      // produce the smallest normal.
      val outputSubnormal = step3.expAdj < (1 - fmt.bias).S
      when(outputSubnormal) {
        // rightShift: SInt(eBits + 2), range [1, bias + mBits + 1]
        // (fp32: [1, 151]).
        val rightShift = (1 - fmt.bias).S - step3.expAdj
        // Include the implicit leading one; it can become round or sticky.
        // resManWithLeadingOne: mBits + 1 bits.
        val resManWithLeadingOne = step3.resMan + (1 << fmt.mBits).U
        resManAfterShift := resManWithLeadingOne >> rightShift.asUInt

        // round = mantissa bit (rightShift - 1).
        roundBitAfterShift := false.B
        for (i <- 0 until (fmt.mBits + 1)) {
          when(rightShift === (i + 1).S) {
            roundBitAfterShift := resManWithLeadingOne(i)
          }
        }

        // sticky = old round/sticky | all mantissa bits below round
        // (index < rightShift - 1).
        stickyBitAfterShift := stickyBit | roundBit | (Seq
          .tabulate(fmt.mBits + 1) { i =>
            Mux(rightShift > (i + 1).S, resManWithLeadingOne(i), false.B)
          })
          .reduce(_ || _)

        // A subnormal result uses biased exponent field 0.
        expDivAdjAfterShift := (0 - fmt.bias).S
      }.otherwise {
        resManAfterShift := step3.resMan
        roundBitAfterShift := roundBit
        stickyBitAfterShift := stickyBit
        expDivAdjAfterShift := step3.expAdj
      }
```

## 第四版：支持零、infinity、NaN，做溢出检查

这部分和浮点乘法、浮点加法类似，这里就不再赘述，按照标准的规定实现就好。

溢出检查：

```scala
      // resManFinal: mBits; overflow uses all ones for maxFinite.
      val resManFinal = Wire(UInt(fmt.mBits.W))

      // resExp: UInt(eBits). In the normal/subnormal path this is the
      // biased exponent [0, 2*bias] (fp32: [0, 254]); overflow overrides it
      // with the infinity exponent.
      val resExp = Wire(UInt(fmt.eBits.W))

      // Handle exponent overflow. Select infinity or the largest finite
      // value from the rounding mode and result sign:
      //   RNE: infinity
      //   RNA: infinity
      //   RUP: +infinity, -maxFinite
      //   RDN: +maxFinite, -infinity
      //   RTZ: maxFinite
      // maxFinite has biased exponent 2^eBits-2 and all-ones mantissa.
      when(expDivAdjAfterPlus > fmt.eMax.S) {
        // Overflow result depends on the rounding mode and sign.
        when(io.roundingMode === RoundingMode.RDN) {
          // Toward negative infinity.
          when(step1.resSign === 0.U) {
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
          when(step1.resSign === 0.U) {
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
        resExp := (expDivAdjAfterPlus + fmt.bias.S).asUInt
        resManFinal := Mux(
          carryAfterPlus,
          0.U,
          resManAfterPlus(fmt.mBits - 1, 0)
        )
      }
```

处理各种特殊的值：

```scala
      // Select the final result from the special-value cases. NaN has
      // priority, then infinity, then zero; otherwise use the finite path.
      // Every branch below assigns all three fields.
      // Widths: finalSign 1 bit, finalExp eBits, finalMan mBits.
      val finalSign = Wire(Bool())
      val finalExp = Wire(UInt(fmt.eBits.W))
      val finalMan = Wire(UInt(fmt.mBits.W))
      when(step1.isZeroA) {
        // A is zero.
        when(step1.isZeroB || step1.isNaNB) {
          // 0 / 0 or 0 / NaN: qNaN.
          finalSign := false.B
          finalExp := fmt.expQNaN
          finalMan := fmt.manQNaN
        }.otherwise {
          // 0 / finite, or 0 / infinity: signed zero.
          finalSign := step1.resSign
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }
      }.elsewhen(step1.isInfA) {
        // A is infinity.
        when(step1.isInfB || step1.isNaNB) {
          // infinity / infinity, or infinity / NaN: qNaN.
          finalSign := false.B
          finalExp := fmt.expQNaN
          finalMan := fmt.manQNaN
        }.otherwise {
          // infinity / finite, or infinity / zero: signed infinity.
          finalSign := step1.resSign
          finalExp := fmt.expInf
          finalMan := fmt.manInf
        }
      }.elsewhen(step1.isNaNA) {
        // A is NaN: canonical qNaN.
        finalSign := false.B
        finalExp := fmt.expQNaN
        finalMan := fmt.manQNaN
      }.otherwise {
        // A is finite non-zero.
        when(step1.isZeroB) {
          // finite / zero: signed infinity.
          finalSign := step1.resSign
          finalExp := fmt.expInf
          finalMan := fmt.manInf
        }.elsewhen(step1.isInfB) {
          // finite / infinity: signed zero.
          finalSign := step1.resSign
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }.elsewhen(step1.isNaNB) {
          // finite / NaN: canonical qNaN.
          finalSign := false.B
          finalExp := fmt.expQNaN
          finalMan := fmt.manQNaN
        }.otherwise {
          // Both operands are finite non-zero.
          finalSign := step1.resSign
          finalExp := resExp
          finalMan := resManFinal
        }
      }
      io.res := fmt.compose(
        finalSign,
        finalExp,
        finalMan
      )

      // Not implemented.
      io.flags := FloatFlags.zero
```

## 第五版：支持五种 exception flags 计算

浮点除法单元的 exception flags 计算和浮点乘法类似，唯一的区别就是，浮点除法确实会计算出 divide by zero 异常，检查起来也很简单。这里也不再赘述，给出相关代码：

计算 tininess before rounding：

```scala
      // Set for every exact quotient below 2^eMin.
      // This is the tininess-before-rounding candidate used in step6.
      val tinyAfterShift = WireDefault(false.B)

      // True when the exact quotient is below 2^eMin. Rounding may still
      // produce the smallest normal.
      val outputSubnormal = step3.expAdj < (1 - fmt.bias).S
      when(outputSubnormal) {
        // The exact quotient is below 2^eMin; rounding may still promote it
        // to the smallest normal.
        tinyAfterShift := true.B
      }
```

计算 tiny after rounding：

```scala
      // Tininess after rounding.
      //
      // IEEE 754 rounds at the destination precision with an unbounded
      // exponent before testing for tininess. This is not the same as the
      // coarser subnormal grid used by step4, so decide from step3:
      //
      //   expAdj <  eMin - 1: always tiny
      //   expAdj >  eMin - 1: never tiny
      //   expAdj == eMin - 1: only an all-ones resMan can carry into 2.0
      val tinyAfterRound = Wire(Bool())
      when(step3.expAdj < (fmt.eMin - 1).S) {
        // Strictly below half the smallest normal: always tiny.
        tinyAfterRound := true.B
      }.elsewhen(step3.expAdj > (fmt.eMin - 1).S) {
        // At or above the smallest normal: never tiny.
        tinyAfterRound := false.B
      }.otherwise {
        // expAdj == eMin - 1: only an all-ones significand can carry.
        when(step3.resMan === ((1 << fmt.mBits) - 1).U) {
          // Recompute the increment from step4 RS at normal precision.
          // This is the rounding that can cross into the smallest normal.
          val incrementForTiny = Common.roundingLogic(
            io.roundingMode,
            step1.resSign,
            step4.roundBit,
            step4.stickyBit,
            step3.resMan(0)
          )

          // Increment => carry to 2.0, i.e. the smallest normal, so not
          // tiny. No increment => the unbounded result is still below the
          // smallest normal, so tiny.
          tinyAfterRound := !incrementForTiny
        }.otherwise {
          // No carry is possible, so the unbounded result remains below the
          // smallest normal.
          tinyAfterRound := true.B
        }
      }
```

剩下就是一些特判：

- 0 / 0 或 infinity / infinity 或出现 sNaN，设置 invalid 异常
- B 是 0 的时候，设置 divide by zero 异常

到这里，就写出了一个符合 IEEE754 的浮点除法单元。

## 从纯组合逻辑到多周期

但是，如果你去观察商用 CPU 的浮点除法指令，你会发现它们通常是用多周期而非流水线实现的，这是有原因的。

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) TT、2GHz 目标下，评估第五版在 FP32 格式下的面积和延迟，结果如下：

- 面积：1044 um^2
- 延迟：4.99 nm

可见用纯组合逻辑实现，面积和延迟都太大了，主要的问题就在于每一轮的商的计算，是把一系列相同的逻辑，串行起来做。如果把这部分逻辑改成一个多周期的状态机，每个周期进行一轮或多轮的更新，就可以大大降低每个周期内的延迟，面积也因为复用少了很多。

因此，很多商用 CPU 的浮点除法指令，它的延迟是可变的，以 [Loongson LA664](https://jia.je/LoongPerf/analysis/floating-point-division/) 为例，它的浮点除法指令的延迟大概是这样组成的：

1. 如果 A 和 B 是特殊值，或者计算结果是特殊值，那就是一个固定的周期数
2. 如果 A 或 B 是 subnormal，需要耗费额外的一个周期来 normalize，然后完成下面的计算
3. 如果 A 除以 B 的商是精确的，也就是从某一轮开始，余数就变成零了，这时候状态机就可以提前结束迭代，节省一些周期
4. 如果 A 除以 B 的商无法精确表示，也就是余数一直不等于零，那么状态机就要一直迭代，直到计算出所有需要的位数，就像上面组合逻辑实现的那样，周期数会很多，正比于 mBits
5. 特别地，如果商是 subnormal，那么计算到 subnormal 的 LSB 及其 rounding 的时候，也可以提前结束，不用把整个商算出来再截断

这样，就在面积可控的情况下，实现了一个多周期的浮点除法单元，并且在一些已经可以提前确定结果的情况下，减少延迟。

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。


