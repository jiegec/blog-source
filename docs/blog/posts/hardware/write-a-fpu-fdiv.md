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

写完[浮点乘法](./write-a-fpu-fmul.md)和[浮点加法](./write-a-fpu-fadd.md)，接下来实现一个浮点除法单元。

<!-- more -->

这一篇的目标是：实现一个符合 IEEE 754 标准的浮点除法单元。

## 浮点除法原理

浮点除法的原理并不复杂，基本思想就是对两个数的尾数列竖式除法。在十进制里，做除法的过程大概就是维护一个当前的余数，初始时余数就是被除数。每一轮从 0 到 9 中选一个最大的数字，使除数乘以这个数字、再乘以相应的十的幂之后不超过当前余数；这个数字就是商的下一位，减掉对应的积得到新的余数，一直这样做下去：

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

浮点除法也是类似的，只不过是在二进制下对两个小数进行除法。对于 normal 数，除数和被除数的最高位都是 1，自然就对齐了；又因为 mBits 相同，把带隐含 1 的尾数同时乘以 2^mBits，就变成整数除法了，指数部分仍是 expA - expB。二进制每一位只有 0 和 1 两种可能，所以每轮需要尝试的也就只有两种。如果是 subnormal，先 normalize 一下，就可以当成 normal 来处理。下面给一个二进制浮点除法的例子，展示 1.375（二进制下 1.011）除以 1.125（二进制下 1.001）的过程：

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

所以在硬件上，一种常见的实现方法是：每一轮先试着用余数减去除数，如果结果非负，就把 1 写进商里，新的余数就是余数减去除数；如果结果为负，就把 0 写进商里，余数恢复成原来的值。这种先试减、差为负时再把余数恢复回去的方法，就叫恢复余数除法。接着把余数乘以二，进入下一轮。经过多轮计算，就可以把商的每一位算出来。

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

接下来就看在硬件上怎么实现恢复余数除法。第一步已经得到了 mBits+1 位的 manAActual 和 manBActual，分别是被除数和除数。下面来看怎么得到商的每一位：

1. 首先来看最高位：如果 manAActual >= manBActual，那么商的最高位就是 1，余数是 manAActual - manBActual；因为最高位的 1 抵消了，余数只有 mBits 位。如果 manAActual < manBActual，那么商的最高位就是 0，余数是 manAActual，需要保留完整的 mBits+1 位。初始的 manAIter(0) 就是 manAActual，这一步算出的余数则记作 manAIter(1)。
2. 从第二轮开始，在比较之前还要把上一轮的余数乘以二：当前这一位商比上一轮低一个权重，所以余数要翻倍。因此要比较的是 manAIter(i) << 1 和 manBActual：如果前者大于或等于后者，商的这一位是 1，新的余数是 (manAIter(i) << 1) - manBActual；否则商的这一位是 0，新的余数是 manAIter(i) << 1

为啥要把第一轮和后续区分开？因为初始的 manAActual 可能比 B 大，而第一轮之后的余数都小于 B；这样左移以后减去 manBActual，结果仍然能保持在 mBits+1 位以内。

这样多轮下来，就得到了商的每一位。结果需要 mBits+1 位的有效数字，所以至少要算出 mBits+1 位商。但在 manAActual < manBActual 的情况下，商的最高位是 0，比如 `1.01 / 1.10 = 0.xx`；不过可以保证这时商的第二位一定是 1，因为 manAActual 乘二以后一定比 manBActual 大。此时商需要重新 normalize，因此要多算一位，一共得到 mBits+2 位商。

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

有了商的每一位以后，根据 MSB 是 1 还是 0 决定尾数截取哪一段；指数则在 expA-expB 的基础上，看是否还要减一：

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

最后，就和之前浮点乘法、浮点加法那样，尾数加一，处理进位和溢出的情况：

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

第三版在第二版的基础上，增加对 subnormal 输入和输出的支持。对于 subnormal 输入，先通过左移进行 normalize：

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

浮点除法单元的 exception flags 计算和浮点乘法类似，唯一的区别就是，浮点除法确实会出现 divide by zero 异常，检查起来也很简单。这里也不再赘述，给出相关代码：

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

到这里，就写出了一个符合 IEEE 754 标准的浮点除法单元。

## 第六版：不恢复余数除法

上面采用的是恢复余数除法，为了先判断余数乘以二和被除数的大小关系，其实就是先做了减法，看差的符号位，再决定上 0 还是上 1。另一种除法的实现方法是，用不恢复余数除法：根据余数是负数还是非负数来决定怎么迭代：

1. 如果余数是负数，那就商上 -1，下一轮的余数是余数 * 2 + B
2. 如果余数是非负数，那就商上 1，下一轮的余数是余数 * 2 - B

看起来商上 -1 很奇怪，但其实只要满足下一轮的余数等于本轮余数 * 2 减去 B 乘以商即可。前面的恢复余数除法里，两种情况也都是符合这个等式的。

这样做的好处是，判断的条件被简化了，缺点是，后续的处理变复杂了。为了恢复出实际的商，还得把 -1 的部分处理一下。一种做法是，记录商的哪些位是 1，哪些位是 -1，得到两个商，再做减法；也可以直接用 0 来表示 -1 的位，那么对商按位取反，就把 1 的部分变成了零，把 -1 的变成了 1，要计算实际的商，那就是商减去按位取反的商。当然，如果最后一轮的余数可能是负数，最后的商还得减去一。这里实现一下后者。

此外，因为余数可能是负数，到最后一步的时候，得到的可能还是负的余数，如果是整数取余，还得给它恢复回来；在浮点除法里，只需要知道它是不是全零，用于计算 sticky bit，不需要计算实际的余数，反而会更简单一些。

接下来看代码，首先是不恢复余数除法部分：

```scala
      // Non-restoring division of the (mBits + 1)-bit significands A and B.
      // The signed partial remainder is kept in two's-complement form and
      // always lies in (-B, B), so mBits + 2 bits suffice.
      // q0 = (A >= B) is the integer bit.  Each remaining fractional
      // quotient digit is +1 or -1: a nonnegative remainder selects +1
      // (encoded as 1) and a negative remainder selects -1 (encoded as 0),
      // followed by 2 * r - B or 2 * r + B respectively.
      val manAIter = Wire(Vec(fmt.mBits + 4, UInt((fmt.mBits + 2).W)))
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
        // The two's-complement sign bit selects the digit: nonnegative
        // subtracts B (+1), negative adds B (-1).  A zero remainder selects
        // +1; the final borrow correction restores it.  resIter(1..mBits + 2)
        // stores the encoded fractional digits.
        when(!manAIter(i)(fmt.mBits + 1)) {
          resIter(i) := true.B
          manAIter(i + 1) := (manAIter(i) << 1) - step1.manBActual
        }.otherwise {
          resIter(i) := false.B
          manAIter(i + 1) := (manAIter(i) << 1) + step1.manBActual
        }
      }
```

和第五版代码类似，就是换了判断条件，以及余数的更新公式。计算完以后，就需要恢复出实际的商：

```scala
      val rFinal = manAIter(fmt.mBits + 3)
      val rNegative = rFinal(fmt.mBits + 1)
      // The signed-digit value sum d(i) * 2^(mBits + 1 - i) is x - (~x),
      // where x = resIter(1..mBits + 2).  Its MSB is always 1 because the
      // first fractional remainder is nonnegative, so the N-bit unsigned
      // difference x - (~x) already gives the nonnegative value.
      val digitX = Cat(resIter)(fmt.mBits + 1, 0)
      val qSigned = digitX - (~digitX)
      // Subtract the final borrow to obtain the ordinary binary prefix:
      // floor(A / B * 2^(mBits + 2)) =
      //   q0 * 2^(mBits + 2) + qSigned - (rFinal < 0).
      val qFrac = qSigned - rNegative.asUInt
      // The corrected remainder is zero iff rFinal is 0 (nonnegative) or
      // -B (negative with a borrow).  Only its nonzero status is needed
      // for the sticky bit.
      val negB = 0.U((fmt.mBits + 2).W) - step1.manBActual
      val remainderNonZero = rFinal =/= 0.U && rFinal =/= negB

      // Concatenate q0 with the converted fractional quotient bits, with q0
      // as the MSB.
      val resMan = Cat(resIter(0), qFrac)
```

后面也相应地更新一下 round/sticky bit 的计算：

```scala
      // When q0 == 1 the round bit is q(mBits + 1), so both q(mBits + 2)
      // (resMan(0)) and the final remainder contribute to sticky.  When
      // q0 == 0 the round bit is q(mBits + 2), so only the final remainder
      // contributes.
      val stickyBit = Mux(
        step3.msb,
        step2.resMan(0) || step2.remainderNonZero,
        step2.remainderNonZero
      )
```

## 第七版：一边迭代一边计算出商

在第六版里，用 0 代表 -1，最后做一次取反求差来算出实际的商。但实际上，这个商也可以在迭代的过程中同时给它算出来。

思路是这样的：同时维护两个数，一个是当前的商 Q，一个是商减去一 QM=Q-1。初始情况下，Q=0，那么 QM=-1，然后开始迭代：

1. 如果本轮的商是 1，那就让 Q 乘以二再加一，其实就是本轮的 1 从右边移位了进去；为了保持 QM=Q-1，QM 就等于 Q 乘以二
2. 如果本轮的商是 -1，那就是 Q 等于 QM 乘以二再加一：QM * 2 + 1 = (Q - 1) * 2 + 1 = Q * 2 - 1，这样就相当于把 -1 从右边移位了进去；为了保持 QM=Q-1，QM 等于 QM 乘以二

这样多轮下来，就得到了最终的 Q 和 QM；再根据最终余数的符号，如果是负数，那就选 QM；如果是非负数，那就选 Q。这样就把加法从关键路径上拿掉了：

```scala
  val step2 = prefix("step2") {
    new {
      // Non-restoring division of the (mBits + 1)-bit significands A and B.
      // The signed partial remainder is kept in two's-complement form and
      // always lies in (-B, B), so mBits + 2 bits suffice.
      // q0 = (A >= B) is the integer bit.  Each remaining fractional
      // quotient digit is +1 or -1: a nonnegative remainder selects +1
      // and a negative remainder selects -1, followed by 2 * r - B or
      // 2 * r + B respectively.
      val manAIter = Wire(Vec(fmt.mBits + 4, UInt((fmt.mBits + 2).W)))
      // On-the-fly quotient conversion maintains Q and QM = Q - 1.
      val qIter = Wire(Vec(fmt.mBits + 3, UInt((fmt.mBits + 2).W)))
      val qmIter = Wire(Vec(fmt.mBits + 3, UInt((fmt.mBits + 2).W)))
      // First quotient bit: q0 = (A >= B), with remainder A - q0 * B.
      manAIter(0) := step1.manAActual
      val q0 = manAIter(0) >= step1.manBActual
      when(q0) {
        manAIter(1) := manAIter(0) - step1.manBActual
      }.otherwise {
        manAIter(1) := manAIter(0)
      }
      qIter(0) := 0.U
      qmIter(0) := ~0.U((fmt.mBits + 2).W)
      for (i <- 1 until (fmt.mBits + 3)) {
        // The two's-complement sign bit selects the digit: nonnegative
        // subtracts B (+1), negative adds B (-1).  A zero remainder selects
        // +1; the final selection between Q and QM applies the borrow
        // correction.
        // For digit +1, {Q, 1} and {Q, 0} are the new Q and QM.  For digit
        // -1, they are {QM, 1} and {QM, 0}.
        when(!manAIter(i)(fmt.mBits + 1)) {
          manAIter(i + 1) := (manAIter(i) << 1) - step1.manBActual
          qIter(i) := Cat(qIter(i - 1)(fmt.mBits, 0), 1.U(1.W))
          qmIter(i) := Cat(qIter(i - 1)(fmt.mBits, 0), 0.U(1.W))
        }.otherwise {
          manAIter(i + 1) := (manAIter(i) << 1) + step1.manBActual
          qIter(i) := Cat(qmIter(i - 1)(fmt.mBits, 0), 1.U(1.W))
          qmIter(i) := Cat(qmIter(i - 1)(fmt.mBits, 0), 0.U(1.W))
        }
      }

      val rFinal = manAIter(fmt.mBits + 3)
      val rNegative = rFinal(fmt.mBits + 1)
      // Select Q when the final remainder is nonnegative, otherwise QM.
      // floor(A / B * 2^(mBits + 2)) =
      //   q0 * 2^(mBits + 2) + qSigned - (rFinal < 0).
      val qFrac = Wire(UInt((fmt.mBits + 2).W))
      when(rNegative) {
        qFrac := qmIter(fmt.mBits + 2)
      }.otherwise {
        qFrac := qIter(fmt.mBits + 2)
      }
      // The corrected remainder is zero iff rFinal is 0 (nonnegative) or
      // -B (negative with a borrow).  Only its nonzero status is needed
      // for the sticky bit.
      val negB = 0.U((fmt.mBits + 2).W) - step1.manBActual
      val remainderNonZero = rFinal =/= 0.U && rFinal =/= negB

      // Concatenate q0 with the converted fractional quotient bits, with q0
      // as the MSB.
      val resMan = Cat(q0, qFrac)
    }
  }
```

## 从纯组合逻辑到多周期

但是，如果你去观察商用 CPU 的浮点除法指令，你会发现它们通常是用多周期而非流水线实现的，这是有原因的。

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) TT、2GHz 目标下，评估第五版在 FP32 格式下的面积和延迟，结果如下：

- 面积：1044 um^2
- 延迟：4.99 ns

可见用纯组合逻辑实现，面积和延迟都太大了。主要问题在于，每一轮商的计算都是把相同的逻辑一层层串起来做。如果把这部分逻辑改成一个多周期的状态机，每个周期更新一轮或多轮，就可以大大降低每个周期内的延迟，面积也因为复用而小了很多。

因此，很多商用 CPU 的浮点除法指令的延迟是可变的。以 [Loongson LA664](https://jia.je/LoongPerf/analysis/floating-point-division/) 为例，它的浮点除法指令延迟大概是这样组成的：

1. 如果 A 和 B 是特殊值，或者计算结果是特殊值，那就是一个固定的周期数
2. 如果 A 或 B 是 subnormal，需要耗费额外的一个周期来 normalize，然后完成下面的计算
3. 如果 A 除以 B 的商是精确的，也就是从某一轮开始，余数就变成零了，这时候状态机就可以提前结束迭代，节省一些周期
4. 如果 A 除以 B 的商无法精确表示，也就是余数一直不等于零，那么状态机就要一直迭代，直到计算出所有需要的位数，就像上面组合逻辑实现的那样，周期数会很多，正比于 mBits
5. 特别地，如果商是 subnormal，那么计算到 subnormal 的 LSB 及其 rounding 的时候，也可以提前结束，不用把整个商算出来再截断

这样就可以在面积可控的情况下实现一个多周期的浮点除法单元，并且在一些可以提前确定结果的情况下减少延迟。

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。


