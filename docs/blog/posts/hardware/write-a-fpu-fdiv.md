---
layout: post
date: 2026-12-18
tags: [fp,fpu,ieee754,fdiv,write-a-fpu]
draft: true
categories:
    - hardware
---

# 动手写一个 FPU（3）：浮点除法单元

## 前言

写完[浮点乘法](./write-a-fpu-fmul.md)和[浮点加法](./write-a-fpu-fadd.md)，接下来实现一个浮点除法单元。

<!-- more -->

这一篇的目标是：实现一个符合 IEEE 754 标准的浮点除法单元。

同系列的三篇博客：

- [动手写一个 FPU（1）：浮点乘法单元](./write-a-fpu-fmul.md)
- [动手写一个 FPU（2）：浮点加法单元](./write-a-fpu-fadd.md)
- [动手写一个 FPU（3）：浮点除法单元](./write-a-fpu-fdiv.md)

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

上面的版本用的是恢复余数除法：每轮先比较余数乘以二和除数的大小，其实也就是先做减法、看差的符号位，再决定这一位商 0 还是 1。另一种实现是不恢复余数除法：根据余数是负数还是非负数来决定这一位商和下一轮的余数：

1. 如果余数是负数，这一位商取 -1，下一轮的余数是余数 * 2 + B
2. 如果余数是非负数，这一位商取 1，下一轮的余数是余数 * 2 - B

商位取 -1 看起来很奇怪，但它仍然满足“下一轮的余数 = 本轮余数 * 2 - B * 这一位商”这个式子，即 $s_{j+1} = 2s_j - q_iB$。恢复余数除法里的两种情况，其实也都符合这个式子。

这样做的好处是判断条件简化了，缺点是后续的处理变复杂了。为了恢复出实际的商，还得处理 -1 的位。一种做法是把商位是 +1 和 -1 的位置分别记录下来，得到两个商再做减法；也可以把 +1 编码成 1、-1 编码成 0，这样按位取反后，原来的 +1 位变成 0、-1 位变成 1，实际商就是原编码减去按位取反的结果。另外，如果最后一轮的余数是负数，最后的商还要再减一。如果是整数取余，还得把它恢复成非负的余数；而在浮点除法里，只需要知道余数恢复后是不是零，用来算 sticky bit，不需要算出实际的余数，反而更简单。这里实现的是后一种做法。

举一个简化的小例子：1.111 / 1.001（只列前四轮）：

1. 第一轮：A >= B，这一位商取 1，余数是 0b01111 - 0b01001 = 0b00110
2. 第二轮：0b00110 是非负数，这一位商取 1，余数是 0b00110 * 2 - 0b1001 = 0b00011
3. 第三轮：0b00011 是非负数，这一位商取 1，余数是 0b00011 * 2 - 0b1001 = 0b11101
4. 第四轮：按 5 位补码看，0b11101 是负数，这一位商取 -1，余数是 0b11101 * 2 + 0b1001 = 0b00011

那么商位就是 (1)(1)(1)(-1)。把 -1 编码成 0 后，商位串是 0b1110；按前面的公式，实际商是 0b1110 - ~0b1110 = 0b1110 - 0b0001 = 0b1101。把最高位当作整数位来读，就是 1.101，所以 1.111 / 1.001 = 1.101 + 余数。最后得到的余数是正的，商不需要再减一。

有一种 Robertson 图可以用来展示这两种除法的区别：横轴是余数乘以二，纵轴是下一轮的余数；图中的分段函数就对应了上面两种除法，什么时候取什么商、下一轮余数怎么算。

先看恢复余数除法。设本轮余数是 $s_j$，下一轮余数是 $s_{j+1}$，则

$$
s_{j+1} =
\begin{cases}
2s_j, & 2s_j < B, \\
2s_j - B, & 2s_j \ge B.
\end{cases}
$$

对应的 Robertson 图如下（实心圆圈表示可以取到的端点，空心圆圈表示取不到的端点）：

![恢复余数除法的 Robertson 图](./write-a-fpu-fdiv-robertson-restoring.png)

接着是不恢复余数除法：

$$
s_{j+1} =
\begin{cases}
2s_j + B, & s_j < 0, \\
2s_j - B, & s_j \ge 0.
\end{cases}
$$

对应的 Robertson 图是：

![不恢复余数除法的 Robertson 图](./write-a-fpu-fdiv-robertson-non-restoring.png)

这样就能直观地看出两种算法的区别。

接下来看代码，首先是不恢复余数除法部分：

```scala
      // Non-restoring division of the (mBits + 1)-bit significands A and B.
      // The signed partial remainder is kept in two's-complement form.
      // After the first quotient bit it lies in [-B, B), so mBits + 2 bits
      // suffice.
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

和第五版的代码类似，只是换了判断条件以及余数的更新公式。算完之后，需要恢复出实际的商：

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

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) TT、2GHz 目标下，评估第五版和第六版在 FP32 格式下的面积和延迟，结果如下：

- 面积：第五版 1044 um^2，第六版 1157 um^2
- 延迟：第五版 4.99 ns，第六版 4.11 ns

第六版的面积大了一些，但延迟明显下降。核心改动是把 Mux 的判断条件，从依赖本轮做差的结果，变成直接看上一轮余数的符号。

## 第七版：SRT 除法

### 理论分析

但是，第六版所用的不恢复余数除法，虽然不依赖本轮的计算结果了，但依然要依赖上一轮的余数的符号。有没有可能，只依赖余数的一部分，使得其计算起来足够快，而不需要等整个余数算出来？这就是 SRT 除法。

它的思想是这样的：为了只依赖余数的一部分，由于余数的最高几位通常决定了它的范围和符号，如果能只通过最高几位来估计它的大小，就可以推断出这一轮的商是多少，那时序就更好了。但你可能有一个疑问：由于进位的存在，最高几位的大小，不是得等进位都算出来才能判断吗？

答案是：既然都是估计了，那最高几位也可以是估计出来的：先假设不会从低位进位过来，比如计算 A + B，直接拿 A 的最高几位加 B 的最高几位估计 A + B 的最高几位，误差也就是来自低位进位与否的那个一。如果能保证在进位与否的两种情况下，都能得到正确的结果，那就不需要等待很长的进位计算出来，时序会改进很多。

但是，回看上面的两种除法，它的函数定义下，下一轮余数的取值和本轮余数的取值是一一对应的，在边界的情况下，必须精确的判断，横坐标落在了哪个区间里，这也是很长的延迟的罪魁祸首。

那么，为了能够估计，只能牺牲一下函数定义：允许一个横坐标对应多个纵坐标，无论选哪个都可以，只要最后能得到正确的商。这样，就可以在不再是函数的“分段函数”里，模糊化边界的判断，只要能确定进位与否都落在某个区间里，就可以用对应区间的公式来计算。

SRT 除法就是这么做的（目前是 Radix-2，意思是每轮处理 1 位的商，后面会讲更高的 Radix）：每一位商可以取 -1、0 和 1 三种情况。在 $-B\le s_j<B$ 的前提下，下一轮余数也要保证 $-B\le s_{j+1}<B$。三种商各自合法的范围是：

- 商取 -1：$-2B \le 2s_j < 0$，此时 $s_{j+1} = 2s_j + B$
- 商取 0：$-B \le 2s_j < B$，此时 $s_{j+1} = 2s_j$
- 商取 1：$0 \le 2s_j < 2B$，此时 $s_{j+1} = 2s_j - B$

这三个范围有重叠：$-B\le 2s_j<0$ 时，-1 和 0 都合法；$0\le 2s_j<B$ 时，0 和 1 都合法。

三种商位各自的合法范围画出来就是下面这张图（图中取 $B=1.5\cdot 2^{mBits}$ 为例，阴影表示重叠部分）：

![Radix-2 SRT 除法三种商位的合法范围](./write-a-fpu-fdiv-robertson-srt-overlap.png)

回忆一下，normalize 之后 $B$ 在 $[2^{mBits}, 2^{mBits+1})$ 内。因此，选商时可以拿 $2^{mBits}$ 作为比较基准，不必再和 $B$ 精确比较，只要看余数的高位来估计就够了。下面说明为什么只看最高 4 位就可以。

把本轮余数左移一位，精确值记为 $z=2s_j$。为了估计它，先对 $s_j$ 做高位估计，记作 $\hat s_j$，再左移一位得到 $\hat z=2\hat s_j$。例如取 $mBits=3$：这时 $B$ 是 4 位整数，$s_j$ 为了能表示 $[-B, B)$ 范围的数，是 5 位有符号整数；$s_j=2s_{j-1}-q_iB$，把 $-q_iB$ 符号扩展后，它和 $2s_{j-1}$ 都是 6 位。估计时只保留最高 4 位，把低 2 位清零。精确相加和清零后相加的对照如下：

```
    xxxxxx          xxxx00
  + yyyyyy       +  yyyy00
  --------       ---------
    zzzzzz          wwww00
```

低位两个 2 位数的和最大是 3+3=6，所以清零后的结果 $\hat s_j$ 不会超过精确的 $s_j$，且两者相差小于 $8=2^{mBits}$，即 $0\le s_j-\hat s_j<2^{mBits}$。前面判商的范围是以 $2s_j$ 为横坐标的，所以要把这个 $s_j$ 的估计左移一位，得到 $\hat z=2\hat s_j$，再去和阈值比较。$\hat z$ 是 $2^{mBits}$ 的倍数，而精确值 $z=2s_j$ 与它的差值满足 $0\le z-\hat z<2^{mBits+1}$。这个误差范围已经足够给出正确的商：

- 如果 $\hat z<-2^{mBits}$，那么商取 $-1$。因为 $\hat z$ 是 $2^{mBits}$ 的倍数，此时 $\hat z\le -2^{mBits+1}$，于是 $z<\hat z+2^{mBits+1}\le0$；又由 $s_j\ge-B$ 得 $z\ge-2B$，仍在商取 $-1$ 的合法范围 $[-2B, 0)$ 内。
- 如果 $\hat z\in[-2^{mBits},0)$，那么商取 $0$。由于 $\hat z$ 是 $2^{mBits}$ 的倍数，这里只能是 $\hat z=-2^{mBits}$，于是 $z\in[-2^{mBits},2^{mBits})$；再由 $2^{mBits}\le B$，在商取 $0$ 的合法范围 $[-B, B)$ 内。
- 如果 $\hat z\ge0$，那么商取 $1$。此时 $z\ge0$，且 $s_j<B$ 保证 $z=2s_j<2B$，仍在商取 $1$ 的合法范围 $[0, 2B)$ 内。

这个构造可以推广到任意 $mBits$：$2s_{j-1}$ 和符号扩展后的 $-q_iB$ 都有 $mBits+3$ 位。保留最高 4 位（含符号位）、把低 $mBits-1$ 位清零后，每个被清掉的部分都小于 $2^{mBits-1}$，两者加起来小于 $2^{mBits}$。也就是说，位宽虽然随 $mBits$ 增长，做高位估计时只需要看最高 4 位。

对应的 Robertson 图如下（图中取 $B=1.5\cdot 2^{mBits}$ 作为例子；竖虚线是 $2s_j=\pm2^{mBits}$，阴影表示两种商位都可选的区间）。图的下方是按 $\hat z$ 选商的三个区间和对应的商位：

![Radix-2 SRT 除法的 Robertson 图](./write-a-fpu-fdiv-robertson-srt.png)

### Carry-Save Adder

接下来的问题是：在硬件上，怎么快速求出两个数之和的最高 4 位？你可能会觉得，直接取它们各自的最高 4 位相加就可以了。但 $s_j$ 是由 $2s_{j-1}-q_{i-1}B$ 得到的，要拿到它的最高 4 位，仍然得等低位进位一路传上来。怎么解决呢？

这里就要引入 Carry-Save Adder（CSA）了。与之相对的是 Carry-Propagate Adder（CPA）：后者会把低位的进位一路传到高位，好处是直接得到精确的和，缺点是延迟很高。CSA 则不直接求精确和，而是把进位单独收集起来：

```
  1110010100  A
+ 0100010111  B
------------
  1010000011  S
 0100010100   C
```

其中，逐位异或的结果 `0b1010000011` 是不进位的和，记为 $S$；逐位与的结果 `0b0100010100` 记为 $C$，标出了哪些位会产生进位。由于进位要进到高一位，权重为 2，所以 $A+B=S+2C$，也就是把 $C$ 左移一位后再相加。这样，两个数相加还是得到两个数，看起来没什么用。别急，CSA 可以推广到三个数：每一位上三个数之和最大是 $1+1+1=3$，不会达到 4。看下面的例子：

```
  1110010100  X
  0011010011  Y
+ 0100010111  Z
------------
  1001010000  S
 0110010111   C
```

此时，$S$ 是三个数的逐位异或，$C$ 是逐位进位（三位中至少两位为 1）：

$$
C_i=(X_i\land Y_i)\lor(X_i\land Z_i)\lor(Y_i\land Z_i).
$$

这样，三个数之和就变成了两个数之和：$X+Y+Z=S+2C$。

这有什么好处？一个数可以保存成 $S+2C$，再参加一个新的 CSA：$A+S+2C=S'+2C'$。这种用两个数 $S$ 和 $C$ 表示一个数的形式叫作 carry-save form。这样，它和其他数相加时，各列的运算彼此独立，本质上就是每列一个全加器，不必等待一条很长的进位链。当然，随着 $C$ 不断左移，来自低位的进位最终还是会传到高位，只是被推迟了很多轮。所以，在硬件里需要对很多个数求和时，通常先用多级 CSA 压缩，最后再用 CPA 求出精确的和。

有了这个工具，就可以把 $s_j$ 表示成 carry-save form：$s_j=S_j+2C_j$。要计算 $s_{j+1}=2s_j-q_iB$ 时，有三种情况：

1. $q_i=-1$：$2s_j+B=2S_j+4C_j+B$。把 $2S_j$、$4C_j$ 和 $B$ 送入 CSA，即可得到新的 $s_{j+1}=S_{j+1}+2C_{j+1}$。
2. $q_i=0$：$s_{j+1}=2s_j$，只需把 $S_j$ 和 $C_j$ 各左移一位：$S_{j+1}=S_j\ll1$，$C_{j+1}=C_j\ll1$。
3. $q_i=1$：$2s_j-B=2S_j+4C_j+\sim B+1$。把 $2S_j+1$（相当于把 $S_j$ 左移一位后在最低位填 1）、$4C_j$ 和 $\sim B$ 送入 CSA，即可得到新的 $s_{j+1}=S_{j+1}+2C_{j+1}$。

此时，只要把 $S_j$ 的最高 4 位和 $2C_j$ 的最高 4 位相加，就能估计 $s_j$，进而选择商位，延迟也就降下来了。

!!! note "其他 CSA 变种"

    上面这种三输入、两输出的 CSA 通常称为 3:2 CSA。还有一种 4:2 CSA：输入是四个 $n$ 位整数 $X,Y,Z,W$ 和一个 1 位的进位输入 $C_{in}$，输出是两个 $n$ 位整数 $S$、$C$ 和一个 1 位的进位输出 $C_{out}$。最低位接收 $C_{in}$，最高位产生 $C_{out}$，它们满足

    $$
    X+Y+Z+W+C_{in}=S+2C+C_{out}\cdot2^n.
    $$

    按位拆开来看，第 $i$ 位（$0\le i<n$）的输入是四个数据位 $X_i,Y_i,Z_i,W_i$，以及来自低位的进位 $C_{in,i}$；输出是 $S_i$、$C_i$ 和送往高位的 $C_{out,i}$。第 $i$ 位满足

    $$
    X_i+Y_i+Z_i+W_i+C_{in,i}=S_i+2(C_i+C_{out,i}),
    $$

    其中 $S=\sum_{i=0}^{n-1}S_i2^i$，$C=\sum_{i=0}^{n-1}C_i2^i$。$C_i$ 和 $C_{out,i}$ 的权重相同，都是高一位的 1。进位逐位相连：

    $$
    C_{in,0}=C_{in},\qquad C_{in,i}=C_{out,i-1}\ (i>0),\qquad C_{out}=C_{out,n-1}.
    $$

    ![4:2 CSA 的进位链](./write-a-fpu-fdiv-csa-4-2.png)

    4:2 CSA 的每一位可以这样实现。记

    $$
    P_1=X_i\oplus Y_i,\qquad P_2=Z_i\oplus W_i,\qquad P_3=P_1\oplus P_2,
    $$

    则输出可以写成

    $$
    S_i=P_3\oplus C_{in,i},\qquad
    C_{out,i}=\operatorname{MUX}(P_1,Z_i,X_i),\qquad
    C_i=\operatorname{MUX}(P_3,C_{in,i},W_i).
    $$

    这里 $\operatorname{MUX}(s,a,b)$ 在 $s=1$ 时取 $a$，否则取 $b$。按上面的定义，$C_{out,i}$ 只和 $X_i,Y_i,Z_i$ 有关，不依赖 $C_{in,i}$；而 $C_i$ 和 $S_i$ 都会用到 $C_{in,i}$。所以，虽然低位的 $C_{out,i}$ 会接到高位的 $C_{in,i+1}$，但 $C_{out,i}$ 的生成不经过 $C_{in,i}$，各列的 $C_{out,i}$ 可以并行算出。

    为了验证，把输入的全部 32 种组合列成真值表。输入列的五位按 $X_i,Y_i,Z_i,W_i,C_{in,i}$ 的顺序写：

    | 输入  | $P_1$ | $P_2$ | $P_3$ | $S_i$ | $C_i$ | $C_{out,i}$ | $C_i+C_{out,i}$ | 输入中 1 的个数 |
    |:-----:|------:|------:|------:|------:|------:|------------:|----------------:|----------------:|
    | 00000 |     0 |     0 |     0 |     0 |     0 |           0 |               0 |               0 |
    | 00001 |     0 |     0 |     0 |     1 |     0 |           0 |               0 |               1 |
    | 00010 |     0 |     1 |     1 |     1 |     0 |           0 |               0 |               1 |
    | 00011 |     0 |     1 |     1 |     0 |     1 |           0 |               1 |               2 |
    | 00100 |     0 |     1 |     1 |     1 |     0 |           0 |               0 |               1 |
    | 00101 |     0 |     1 |     1 |     0 |     1 |           0 |               1 |               2 |
    | 00110 |     0 |     0 |     0 |     0 |     1 |           0 |               1 |               2 |
    | 00111 |     0 |     0 |     0 |     1 |     1 |           0 |               1 |               3 |
    | 01000 |     1 |     0 |     1 |     1 |     0 |           0 |               0 |               1 |
    | 01001 |     1 |     0 |     1 |     0 |     1 |           0 |               1 |               2 |
    | 01010 |     1 |     1 |     0 |     0 |     1 |           0 |               1 |               2 |
    | 01011 |     1 |     1 |     0 |     1 |     1 |           0 |               1 |               3 |
    | 01100 |     1 |     1 |     0 |     0 |     0 |           1 |               1 |               2 |
    | 01101 |     1 |     1 |     0 |     1 |     0 |           1 |               1 |               3 |
    | 01110 |     1 |     0 |     1 |     1 |     0 |           1 |               1 |               3 |
    | 01111 |     1 |     0 |     1 |     0 |     1 |           1 |               2 |               4 |
    | 10000 |     1 |     0 |     1 |     1 |     0 |           0 |               0 |               1 |
    | 10001 |     1 |     0 |     1 |     0 |     1 |           0 |               1 |               2 |
    | 10010 |     1 |     1 |     0 |     0 |     1 |           0 |               1 |               2 |
    | 10011 |     1 |     1 |     0 |     1 |     1 |           0 |               1 |               3 |
    | 10100 |     1 |     1 |     0 |     0 |     0 |           1 |               1 |               2 |
    | 10101 |     1 |     1 |     0 |     1 |     0 |           1 |               1 |               3 |
    | 10110 |     1 |     0 |     1 |     1 |     0 |           1 |               1 |               3 |
    | 10111 |     1 |     0 |     1 |     0 |     1 |           1 |               2 |               4 |
    | 11000 |     0 |     0 |     0 |     0 |     0 |           1 |               1 |               2 |
    | 11001 |     0 |     0 |     0 |     1 |     0 |           1 |               1 |               3 |
    | 11010 |     0 |     1 |     1 |     1 |     0 |           1 |               1 |               3 |
    | 11011 |     0 |     1 |     1 |     0 |     1 |           1 |               2 |               4 |
    | 11100 |     0 |     1 |     1 |     1 |     0 |           1 |               1 |               3 |
    | 11101 |     0 |     1 |     1 |     0 |     1 |           1 |               2 |               4 |
    | 11110 |     0 |     0 |     0 |     0 |     1 |           1 |               2 |               4 |
    | 11111 |     0 |     0 |     0 |     1 |     1 |           1 |               2 |               5 |

    把五个输入中 1 的个数记为 $k$，从表中可以看出，$S_i$ 是 $k$ 的奇偶位，而 $C_i+C_{out,i}=\lfloor k/2\rfloor$。因此每一位都满足上面的逐位等式。

    把所有位按权重 $2^i$ 相加，中间的 $C_{out,i}$ 与更高一位的 $C_{in,i+1}$ 抵消，只剩整个 4:2 CSA 的 $C_{in}$ 和最高位产生的 $C_{out}$。后者权重为 $2^n$，这正是最前面的整体公式里 $C_{out}\cdot2^n$ 的来源。

### 代码实现

接下来看代码实现。首先，把初始余数设为 $A-B$。由于 $A,B$ 都是 normalized 后的尾数，$A-B\in[-B,B)$，正好满足后面 SRT 迭代的前提。计算 $A-B$ 时可以用 CSA 来做：$A-B=A+\sim B+1$，直接得到余数的 carry-save form。

```scala
      val bUInt = step1.manBActual.pad(fmt.mBits + 3)
      val negBUInt = ~bUInt
      val sumIter =
        Wire(Vec(fmt.mBits + 3, UInt((fmt.mBits + 3).W)))
      val carryIter =
        Wire(Vec(fmt.mBits + 3, UInt((fmt.mBits + 2).W)))

      // Equal-width 3:2 carry-save adder.  Both sum and carry have the
      // operand width; carry is returned unshifted.
      def csa(a: UInt, b: UInt, c: UInt): (UInt, UInt) = {
        val w = a.getWidth
        assert(b.getWidth == w)
        assert(c.getWidth == w)
        val sum = a ^ b ^ c
        val carry = (a & b) | (a & c) | (b & c)
        (sum, carry)
      }

      // Initial residual R(0) = A - B = A + ~B + 1.  Use one 3:2 CSA so
      // no separate wide subtractor is needed on the input path.
      val aUInt = step1.manAActual.pad(fmt.mBits + 3)
      val (initSum, initCarry) =
        csa(aUInt, negBUInt, 1.U((fmt.mBits + 3).W))
      sumIter(0) := initSum
      carryIter(0) := initCarry(fmt.mBits + 1, 0)
```

接下来，用 $S$ 和 $C$ 的最高 4 位之和估计商位。按商位取 $-1$、$0$ 或 $1$，并行地用三个 CSA 算三种情况下新的余数，再用 MUX 选出下一轮的余数）。同时记录本轮的商位：`posDigit` 记录商为 $1$ 的位，`negDigit` 记录商为 $-1$ 的位，两者均未记录的位商为 $0$。

```scala
      // One independent Bool per quotient digit.  posDigit(0) is the
      // peeled integer digit q0 = +1; the loop fills the fractional
      // digits.  Cat(posDigit) assembles the sign-digit bit masks.
      val posDigit = Wire(Vec(fmt.mBits + 3, Bool()))
      val negDigit = Wire(Vec(fmt.mBits + 3, Bool()))
      posDigit(0) := true.B
      negDigit(0) := false.B

      for (i <- 0 until (fmt.mBits + 2)) {
        // Operands to the update CSA: 2*sum + 4*carry - qB.
        val sumShift =
          Cat(sumIter(i)(fmt.mBits + 1, 0), 0.U(1.W))
        val carryShift =
          Cat(carryIter(i)(fmt.mBits, 0), 0.U(2.W))
        // Raw 4-bit slices for the high-bit estimate.
        val sumTop =
          sumIter(i)(fmt.mBits + 2, fmt.mBits - 1)
        val carryTop =
          carryIter(i)(fmt.mBits + 1, fmt.mBits - 2)
        // Low 4 bits of the two floor values.  Their sum modulo 16 is
        // the signed 4-bit TS described above.
        val estimate = (sumTop +& carryTop)(3, 0).asSInt
        // Precompute all three CSA candidates in parallel with digit
        // selection.  For q = +1, add 1 to the shifted sum and use ~B,
        // since (2 * sum + 1) + 4 * carry + ~B = 2R - B.
        val sumShiftPlusOne =
          Cat(sumIter(i)(fmt.mBits + 1, 0), 1.U(1.W))
        val (sumPos, carryPos) = csa(sumShiftPlusOne, carryShift, negBUInt)
        val (sumNeg, carryNeg) = csa(sumShift, carryShift, bUInt)
        val (sumZero, carryZero) =
          csa(sumShift, carryShift, 0.U((fmt.mBits + 3).W))
        val digitPositive = estimate >= 0.S
        val digitNegative = estimate < -1.S
        when(digitPositive) {
          // q = +1
          sumIter(i + 1) := sumPos
          carryIter(i + 1) := carryPos(fmt.mBits + 1, 0)
        }.elsewhen(digitNegative) {
          // q = -1
          sumIter(i + 1) := sumNeg
          carryIter(i + 1) := carryNeg(fmt.mBits + 1, 0)
        }.otherwise {
          // q = 0
          sumIter(i + 1) := sumZero
          carryIter(i + 1) := carryZero(fmt.mBits + 1, 0)
        }
        posDigit(i + 1) := digitPositive
        negDigit(i + 1) := digitNegative
      }
```

最后，再用一个 CPA 把余数从 carry-save form 还原成精确值：

```scala
      // Final residual R = sum + 2*carry, kept modulo the signed
      // mBits + 2-bit residual width.
      val finalS =
        (sumIter(fmt.mBits + 2)(fmt.mBits + 1, 0) +
          Cat(
            carryIter(fmt.mBits + 2)(fmt.mBits, 0),
            0.U(1.W)
          )).asSInt
```

根据 `posDigit`、`negDigit` 和精确余数的符号，恢复出实际的商：

```scala
      val rNegative = finalS(fmt.mBits + 1)
      // resMan = posDigits - negDigits - (rNegative ? 1 : 0), computed as a
      // single N-bit addition using the carry-in:
      //   pos + ~neg + (rNegative ? 0 : 1)
      // posBits/negBits are the per-digit Bool arrays concatenated in
      // most-significant-first order.
      val posBits = Cat(posDigit)
      val negBits = Cat(negDigit)
      val resSum =
        posBits + (~negBits) +
          (!rNegative).asUInt
      val resMan = resSum(fmt.mBits + 2, 0)
```

最后判断精确余数是否为零，用来计算 sticky bit；注意 `finalS == -B` 也要按零处理：

```scala
      // Corrected residual is zero iff finalS is 0 or -B; precompute -B in
      // the same mBits + 2 residual width and compare, avoiding a second
      // full adder after the final CPA.
      val bSmall = bUInt(fmt.mBits + 1, 0)
      val negBSmall = (0.U((fmt.mBits + 2).W) - bSmall).asSInt
      val remainderNonZero = finalS =/= 0.S && finalS =/= negBSmall
```

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) TT、2GHz 目标下，评估第五版到第七版的 FP32 面积和延迟，结果如下：

- 面积：第五版 1044 um^2，第六版 1157 um^2，第七版 714 um^2
- 延迟：第五版 4.99 ns，第六版 4.11 ns，第七版 4.09 ns

第七版的面积小了不少，延迟却只降低了 0.02 ns。这可能是因为 FP32 的 mBits 只有 23，即使使用 CPA，进位链也没有长到成为主要瓶颈，简化商选择的收益也就没有那么明显。换到 FP64 再对比：

- 面积：第六版 5398 um^2，第七版 2512 um^2
- 延迟：第六版 10.02 ns，第七版 8.27 ns

这时优势就明显了：FP64 的 CPA 进位链长得多；换成 CSA 并只用高位取商之后，关键路径就短了许多。

这里的 SRT 实现采用多路 CSA 并行：先选出商位，再从多路 CSA 的结果中选出正确的那一路。按论文 [SRT Division Architectures and Implementations](https://ieeexplore.ieee.org/document/614875/) 的分类，这属于 Overlapped remainder formation（重叠余数生成）的方式。图中 QSLC 是商选择逻辑（quotient selection logic），根据余数的高几位选择商位。图片取自论文 Figure 4 的上半部分（下半部分是级联）：

![重叠余数生成的 SRT 除法结构：先由 QSLC 选商，再多路 CSA 并行计算并选择结果](./write-a-fpu-fdiv-srt-overlapped-remainder.png)

这样做时序较好，但代价是面积较大。也可以反过来，先求出商，再用商通过 MUX 选择 CSA 的输入，这样只需要一份 CSA。图片取自论文 Figure 2：

![先求商再选择 CSA 输入的 SRT 除法结构：只需要一份 CSA](./write-a-fpu-fdiv-srt-select-then-csa.png)

## 多周期第一版：从纯组合逻辑到多周期

但是，如果你去观察商用 CPU 的浮点除法指令，你会发现它们通常是用多周期而非流水线实现的，这是有原因的。

根据上面的数据，用纯组合逻辑实现浮点除法，面积和延迟都太大了。主要问题在于，每一轮商的计算都是把相同的逻辑一层层串起来做。如果把这部分逻辑改成一个多周期的状态机，每个周期更新一轮或多轮，就可以大大降低每个周期内的延迟，面积也因为复用而小了很多。

因此，很多商用 CPU 的浮点除法指令的延迟是可变的。以 [Loongson LA664](https://jia.je/LoongPerf/analysis/floating-point-division/) 为例，它的浮点除法指令延迟大概是这样组成的：

1. 如果 A 和 B 是特殊值，或者计算结果是特殊值，那就是一个固定的周期数
2. 如果 A 或 B 是 subnormal，需要耗费额外的一个周期来 normalize，然后完成下面的计算
3. 如果 A 除以 B 的商是精确的，也就是从某一轮开始，余数就变成零了，这时候状态机就可以提前结束迭代，节省一些周期
4. 如果 A 除以 B 的商无法精确表示，也就是余数一直不等于零，那么状态机就要一直迭代，直到计算出所有需要的位数，就像上面组合逻辑实现的那样，周期数会很多，正比于 mBits
5. 特别地，如果商是 subnormal，那么计算到 subnormal 的 LSB 及其 rounding 的时候，也可以提前结束，不用把整个商算出来再截断

这样就可以在面积可控的情况下实现一个多周期的浮点除法单元，并且在一些可以提前确定结果的情况下减少延迟。计算商的部分，实现的是 radix-16 的除法，4 bit/cycle。

另一方面，Intel CPU 的单精度浮点除法延迟也有明显的代际差异：在 [Agner Fog 的指令表](https://www.agner.org/optimize/instruction_tables.pdf)里，Haswell 的 DIVSS/DIVPS 延迟仍是一个 10–13 个周期的范围，Broadwell 则变成固定的 11 个周期；[uops.info](https://uops.info/html-instr/VDIVPS_YMM_YMM_YMM.html)上 Arrow Lake-P 的 VDIVPS 更是只有 7 个周期。整数除法则因核心而异：Arrow Lake 的 P 核是固定延迟，E 核给出的仍是延迟范围。

开源实现的思路也各不相同：

- [berkeley-hardfloat](https://github.com/ucb-bar/berkeley-hardfloat) 提供两种浮点除法单元：
    - DivSqrtRecFN_small：radix-2 的恢复余数除法，可配置为每周期进行一轮（1 bit/cycle），或打开 `divSqrtOpt_twoBitsPerCycle` 后每周期进行两轮（2 bit/cycle，相当于 radix-4）
    - DivSqrtRecF64_mulAddZ31：用牛顿迭代法求商，只支持 FP64
- [fudian](https://github.com/OpenXiangShan/fudian) 则是 radix-4 的 SRT 除法，每周期执行两轮 radix-4 迭代（商从 -2 到 2 的整数范围选取），相当于 radix-16（4 bit/cycle）
- [cvfpu](https://github.com/openhwfoundation/cvfpu) 提供两种浮点除法单元：
    - fpnew_divsqrt_th_64_multi：来自 T-Head OpenC910，支持多种格式，使用 radix-16 的 SRT 除法（商从 -9 到 9 的整数范围选取），而不是两轮 radix-4 SRT 级联
    - fpnew_divsqrt_th_32：来自 T-Head OpenE906，只支持 FP32，使用 radix-4 的 SRT 除法
    - cvfpu 曾经还有自己的 divsqrt 实现，但已经被 T-Head 的两种实现[替代](https://github.com/openhwfoundation/cvfpu/commit/81c4cf05ccc68cc57bedc84f17ed85d37dceac9f)

因此，它们完成一次除法的延迟（周期数）也不同：

| Version               | Radix    | FP32 Division                           | FP64 Division                           |
|-----------------------|----------|-----------------------------------------|-----------------------------------------|
| hardfloat small 1-bit | radix-2  | 1(special)/25(manA>=manB)/26(manA<manB) | 1(special)/54(manA>=manB)/55(manA<manB) |
| hardfloat small 2-bit | radix-4  | 1(special)/14(non-special)              | 1(special)/28(non-special)              |
| hardfloat F64         | N/A      | N/A                                     | 1(special)/18(non-special)              |
| fudian                | radix-16 | 3-11                                    | 3-18                                    |
| fpnew th 64 multi     | radix-16 | 6/7/12                                  | 6/7/19                                  |
| fpnew th 32           | radix-4  | 1/3/4/15/17                             | N/A                                     |

这里的延迟定义为：若浮点除法单元在周期 i 握手并接收一个请求，则在周期 i+lat 时输出合法数据，包括商和 exception flags。fudian 的实现会提前一个周期给出 valid 信号；但为了统一口径，这里以数据 valid 的那个周期计算延迟。

分析这些延迟可以看出，恢复余数或者 SRT 除法的延迟，大体由固定的周期开销和根据 mBits、radix 算出的迭代周期数组成。此外还可能针对不同情况提前结束（特殊值、检测到余数为零），某些情况下也会额外多花几个周期（subnormal）。其中，radix-4 相比 radix-2 的提升很明显；但 mBits 就那么大，固定开销也不小，所以 radix-16 相比 radix-4 的改进已经比较有限。继续增大 radix，比如到 radix-32，可能也就只多省下几个周期。

再看我们的实现：第七版的 FP32 延迟是 4.09 ns，FP64 延迟是 8.27 ns，主要瓶颈是多轮商的计算。其中 FP32 计算了 25 轮，FP64 计算了 54 轮。先不考虑其他部分的逻辑，粗略平均下来，每一轮大约是 0.16 ns。如果改成多周期、每周期只做一轮 radix-2 的 SRT 除法，时序余量应该会比较充裕；这样每周期还可以做更大 radix 的除法，比如 radix-4 甚至 radix-16，从而减少周期数。

多周期第一版把第七版从组合逻辑改成状态机，从而变成多周期的计算。首先是 I/O 上，采用 Decoupled（ready-valid）握手来作为输入信号，Valid 做完输出信号（没有反压）：

```scala
class FDivMultiCycleReq(val fmt: FloatFmt) extends Bundle {

  /** Raw bits of the first operand. */
  val a = Input(UInt(fmt.width.W))

  /** Raw bits of the second operand. */
  val b = Input(UInt(fmt.width.W))

  /** Rounding mode input. */
  val roundingMode = Input(RoundingMode())

  /** Tininess mode input. */
  val tininessMode = Input(TininessMode())
}

class FDivMultiCycleResp(val fmt: FloatFmt) extends Bundle {

  /** Raw bits of the result. */
  val res = Output(UInt(fmt.width.W))

  /** Exception flags. */
  val flags = Output(new FloatFlags)
}

/** Inputs and result of a multi-cycle floating-point divider.
  *
  * @param fmt
  *   format of the operands and the result
  */
class FDivMultiCycleIO(val fmt: FloatFmt) extends Bundle {
  val input = Flipped(Decoupled(new FDivMultiCycleReq(fmt)))
  val output = Valid(new FDivMultiCycleResp(fmt))
}
```

实现方面，简单地分成三个状态：sInput、sIterate 和 sOutput。sInput 就是原来的第一步，把输入存下来，把 subnormal 转成 normal，再计算 A - B 得到初始的 carry-save form；sIterate 就是每一轮的 radix-2 SRT；sOutput 就是把商给计算出来，剩下的 rounding 和 exception flag 计算。具体实现这里就不写了，只是把计算逻辑拆分成了多周期。

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) TT、2GHz 目标下，再评估第七版和多周期第一版的面积和延迟，结果如下：

- FP32 面积：第七版 714 um^2，多周期第一版 186 um^2
- FP32 延迟：第七版 4.09 ns，多周期第一版 0.46 ns
- FP64 面积：第七版 2512 um^2，多周期第一版 387 um^2
- FP64 延迟：第七版 8.27 ns，多周期第一版 0.49 ns

可见完全满足了 2GHz 的频率要求，实际延迟可能会更低，因为达到频率要求后就没有继续优化了。可见，改成多周期之后，省下了大量的面积，因为原来每一轮的组合逻辑不能复用；而改成多周期以后，radix-2 的 SRT 除法只有了一份逻辑。

最后，把多周期第一版的延迟也放到表格里，和前面的开源实现一起比较：

| Version               | Radix    | FP32 Division                           | FP64 Division                           |
|-----------------------|----------|-----------------------------------------|-----------------------------------------|
| hardfloat small 1-bit | radix-2  | 1(special)/25(manA>=manB)/26(manA<manB) | 1(special)/54(manA>=manB)/55(manA<manB) |
| hardfloat small 2-bit | radix-4  | 1(special)/14(non-special)              | 1(special)/28(non-special)              |
| hardfloat F64         | N/A      | N/A                                     | 1(special)/18(non-special)              |
| fudian                | radix-16 | 3-11                                    | 3-18                                    |
| fpnew th 64 multi     | radix-16 | 6/7/12                                  | 6/7/19                                  |
| fpnew th 32           | radix-4  | 1/3/4/15/17                             | N/A                                     |
| our multicycle v1     | radix-2  | 26                                      | 55                                      |

## 多周期第二版：每周期做两个 radix-2 SRT 除法

接下来，就在多周期第一版的基础上，尝试改进延迟。既然多周期第一版的问题是，每周期只做一次 radix-2 SRT 除法，时序还有很多余量，那就每周期做两次 radix-2 SRT 除法，实现 2 bit/cycle 的效果。实现也很简单，就是把原来的 radix-2 SRT 除法逻辑封装成一个 Scala 函数，然后每周期做两次函数调用，实现组合逻辑的级联；然后更新状态机，根据 mBits 的奇偶性判断怎么取结果：

```scala
  // Three control states: input decode, radix-2 SRT iterations, output
  // normalization/rounding.  There are mBits + 2 radix-2 digits in total and
  // each iteration cycle produces two of them, except the last cycle of an
  // odd-length format (e.g. fp32 has 25 digits), which produces one.
  val sInput :: sIterate :: sOutput :: Nil = Enum(3)
  val state = RegInit(sInput)
  val totalDigits = fmt.mBits + 2
  val iterCycles = (totalDigits + 1) / 2
  val oddDigits = totalDigits % 2 == 1
  val lastCycle = (iterCycles - 1).U
  val iter = RegInit(0.U(log2Ceil(iterCycles).W))

  /** Advance the radix-2 SRT recurrence by one digit.
    *
    * Returns the next carry-save residual and the quotient masks after
    * shifting in one digit.
    */
  def srtStep(
      sumIn: UInt,
      carryIn: UInt,
      posIn: UInt,
      negIn: UInt
  ): (UInt, UInt, UInt, UInt) = {
    // Operands to the update CSA: 2*sum + 4*carry - qB.
    val sumShift = Cat(sumIn(fmt.mBits + 1, 0), 0.U(1.W))
    val carryShift = Cat(carryIn(fmt.mBits, 0), 0.U(2.W))
    // Raw 4-bit slices for the high-bit estimate.
    val sumTop = sumIn(fmt.mBits + 2, fmt.mBits - 1)
    val carryTop = carryIn(fmt.mBits + 1, fmt.mBits - 2)
    // Low 4 bits of the two floor values.  Their sum modulo 16 is
    // the signed 4-bit TS described above.
    val estimate = (sumTop +& carryTop)(3, 0).asSInt
    // Precompute all three CSA candidates in parallel with digit
    // selection.  For q = +1, add 1 to the shifted sum and use ~B,
    // since (2 * sum + 1) + 4 * carry + ~B = 2R - B.
    val sumShiftPlusOne = Cat(sumIn(fmt.mBits + 1, 0), 1.U(1.W))
    val (sumPos, carryPos) = csa(sumShiftPlusOne, carryShift, negBUInt)
    val (sumNeg, carryNeg) = csa(sumShift, carryShift, bUInt)
    val (sumZero, carryZero) =
      csa(sumShift, carryShift, 0.U((fmt.mBits + 3).W))
    val digitPositive = estimate >= 0.S
    val digitNegative = estimate < -1.S
    // q = +1 / -1 / 0
    val nextSum = Mux(
      digitPositive, sumPos,
      Mux(digitNegative, sumNeg, sumZero)
    )
    val nextCarry = Mux(
      digitPositive, carryPos(fmt.mBits + 1, 0),
      Mux(
        digitNegative,
        carryNeg(fmt.mBits + 1, 0),
        carryZero(fmt.mBits + 1, 0)
      )
    )
    // Append this digit to the signed-digit quotient masks.  Starting with
    // q0 = +1 in posReg, shifting left places q0 at bit mBits + 2 after
    // all mBits + 2 digits.
    val nextPos = Cat(posIn(fmt.mBits + 1, 0), digitPositive.asUInt)
    val nextNeg = Cat(negIn(fmt.mBits + 1, 0), digitNegative.asUInt)
    (nextSum, nextCarry, nextPos, nextNeg)
  }

  // Two radix-2 SRT digit steps per iteration cycle.  The second step consumes
  // the first step's next residual/digit masks.  If the total number of
  // digits is odd, the final cycle performs only the first step so the
  // quotient masks are shifted exactly mBits + 2 times.
  val (sum1, carry1, pos1, neg1) =
    srtStep(sumReg, carryReg, posReg, negReg)
  val (sum2, carry2, pos2, neg2) =
    srtStep(sum1, carry1, pos1, neg1)
  val lastSingleStep = if (oddDigits) iter === lastCycle else false.B
  val nextSum = Mux(lastSingleStep, sum1, sum2)
  val nextCarry = Mux(lastSingleStep, carry1, carry2)
  val nextPos = Mux(lastSingleStep, pos1, pos2)
  val nextNeg = Mux(lastSingleStep, neg1, neg2)

  when(state === sIterate) {
    sumReg := nextSum
    carryReg := nextCarry
    posReg := nextPos
    negReg := nextNeg
    when(iter === lastCycle) {
      state := sOutput
    }.otherwise {
      iter := iter + 1.U
    }
  }
```

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) TT、2GHz 目标下，再评估多周期第一版和多周期第二版的面积和延迟，结果如下：

- FP32 面积：多周期第一版 186 um^2，多周期第二版 213 um^2
- FP32 延迟：多周期第一版 0.46 ns，多周期第二版 0.48 ns
- FP64 面积：多周期第一版 387 um^2，多周期第二版 437 um^2
- FP64 延迟：多周期第一版 0.49 ns，多周期第二版 0.49 ns

也还是满足 2GHz 的时序要求的，面积多了一些，但从延迟上来讲，是非常值得的：

| Version               | Radix    | FP32 Division                           | FP64 Division                           |
|-----------------------|----------|-----------------------------------------|-----------------------------------------|
| hardfloat small 1-bit | radix-2  | 1(special)/25(manA>=manB)/26(manA<manB) | 1(special)/54(manA>=manB)/55(manA<manB) |
| hardfloat small 2-bit | radix-4  | 1(special)/14(non-special)              | 1(special)/28(non-special)              |
| hardfloat F64         | N/A      | N/A                                     | 1(special)/18(non-special)              |
| fudian                | radix-16 | 3-11                                    | 3-18                                    |
| fpnew th 64 multi     | radix-16 | 6/7/12                                  | 6/7/19                                  |
| fpnew th 32           | radix-4  | 1/3/4/15/17                             | N/A                                     |
| our multicycle v1     | radix-2  | 26                                      | 55                                      |
| our multicycle v2     | radix-4  | 14                                      | 28                                      |

不过，如果每周期做三个 radix-2 SRT 除法，就达不到 2 GHz 的频率目标了：FP64 的延迟会增加到 0.53 ns。周期数倒是能分别降到 10（FP32）和 19（FP64），低于第二版的 14 和 28。可见，想进一步提高 radix，还需要继续优化时序。如果能优化到 radix-16，那么周期数就能进一步降到 8（FP32）和 15（FP64）。

## 多周期第三版：引入 radix-4 SRT 除法

### 理论分析

为了进一步提高性能，需要引入更高 radix 的 SRT 除法。上面推导了 radix-2 的 SRT 除法，下面来看 radix-4。

radix-4 的 SRT 除法通常有两组商位可选：$\{-3, -2, -1, 0, 1, 2, 3\}$ 和 $\{-2, -1, 0, 1, 2\}$。前者冗余较大，商位的选择可以更简单，但需要更多的 CSA 运算，面积也更大；后者冗余较小，商位的选择需要更精确一些，时序可能有劣势。fudian 用的是后者。

先看冗余较大的 $\{-3, -2, -1, 0, 1, 2, 3\}$ 这一组。它的最大商位为 3，余数范围可以保持在 $s_j \in [-B, B)$。余数的迭代公式为 $s_{j+1} = 4s_j - q_iB$，对应的 Robertson 图如下（阴影表示相邻两个商位都合法的重叠范围）：

![Radix-4 SRT 除法（商位为 -3 到 3）的 Robertson 图](./write-a-fpu-fdiv-robertson-srt-radix4-q3.png)

再看冗余更小的 $\{-2, -1, 0, 1, 2\}$ 这一组。它相当于从上一张图中只保留 $q_i=-2$ 到 $2$ 的线段；把这组商位的 Robertson 图叠在上一张图上（灰色是完整集合，彩色是子集）：

![Radix-4 SRT 除法子集叠加图](./write-a-fpu-fdiv-robertson-srt-radix4-q2-overlay.png)

去掉 $\pm3$ 后，$s_j$ 靠近 $\pm B$ 时，$4s_j$ 会接近 $\pm4B$，即使取最大的商位 $2$，下一轮余数也会超出 $[-B, B)$。因此需要缩小余数范围，下面来推导新的范围到底有多大。

假设希望余数始终落在 $[-M,M)$ 内。如果 $s_j$ 从左侧趋近 $M$，那么 $4s_j$ 趋近 $4M$；此时即使取最大的商位 $q_i=2$，下一轮余数也趋近 $4M-2B$。要让它仍小于 $M$，必须有

$$
4M-2B\le M,
$$

也就是 $M\le 2B/3$。

这个上界是可以达到的。取 $M=2B/3$ 时，为了让 $s_{j+1}\in[-M,M)$，五个商位对应的 $4s_j$ 范围分别是：

- $q_i=-2$：$[-8B/3,-4B/3)$
- $q_i=-1$：$[-5B/3,-B/3)$
- $q_i=0$：$[-2B/3,2B/3)$
- $q_i=1$：$[B/3,5B/3)$
- $q_i=2$：$[4B/3,8B/3)$

这五个区间的并集正好覆盖 $[-8B/3,8B/3)$，相邻区间重叠 $B/3$。因此，对任意 $s_j\in[-2B/3,2B/3)$，都能找到合法的商位，使下一轮余数仍在该范围内。结合上面的上界，$[-2B/3,2B/3)$ 就是这组商位能保持的最宽对称余数范围。图中虚线框出的是收窄后的范围，下方五条横条按颜色标出了上面列出的五个 $4s_j$ 区间。

能不能再缩小商位集合？如果取 $\{-1, 0, 1\}$ 这一组，最大的商位只有 $1$，同样的推导会给出 $4M-B\le M$，也就是 $M\le B/3$。此时余数只能落在 $[-B/3,B/3)$ 内，连 $[0,B)$ 范围内的余数都无法全部容纳，因此同样不可行。所以 radix-4 的商位通常只有上面两组选择。

### P-D 图

接下来推导如何根据余数的高位判断商。先回顾 radix-2 SRT：为什么只保留余数的最高 4 位（也就是忽略来自更低位的进位），就足以估计商。

![Radix-2 SRT 除法中各商位的实际余数合法范围与右侧估计余数刻度](./write-a-fpu-fdiv-pd-radix2.png)

图中横轴是 $B$ 的取值，左侧纵轴是实际余数 $z=2s_j$，以 $W=2^{mBits}$ 为单位。四种底色标出每个位置有哪些商位合法；右侧纵轴列出 $\hat z$ 的每个可能取值（从 $-5W$ 到 $3W$）以及对应的选择。这类图称为 P-D 图，P 表示余数（partial remainder），D 表示除数（divisor）。

记误差 $e=z-\hat z$，则 $0\le e<2W$，且 $\hat z$ 是 $W$ 的整数倍。把右侧纵轴上的每个 $\hat z$ 代入 $z\in[\hat z,\hat z+2W)$，可以核对相应的实际 $z$ 都落在图中对应的合法色带内，因此这样选商不会选错。

下面考虑 radix-4 SRT 的 $\{-3, -2, -1, 0, 1, 2, 3\}$ 这组商。因为 $s_{j+1}=4s_j-q_iB$，需要估计的是 $4s_j$。为了保证选商有足够的精度，这里取最高 6 位来估计。为书写方便，本节以下把估计量的单位重新记为

$$
W=2^{mBits-1}=\frac12\times2^{mBits}.
$$

此时 $\hat z$ 是 $W$ 的整数倍，并且

$$
0\le e=z-\hat z<2W.
$$

![Radix-4 SRT 中商位的合法范围与基于六位估计的选择规则](./write-a-fpu-fdiv-pd-radix4.png)

左图沿用 radix-2 的画法，用实际余数 $z$ 标出每个区间有哪些商位合法。右图给出根据 6 位估计选商的区域；最右侧纵轴列出 $\hat z$ 从 $-17W$ 到 $15W$ 的全部可能取值以及对应的选择，若同一个 $\hat z$ 在不同 $B$ 下会选到不同商位，就并列写出。具体的选择规则如下：

- 当 $2W\le B<\frac52W$ 时：
    - 当 $\hat z\le-7W$ 时，选 $q_i=-3$；
    - 当 $\hat z\in\{-6W,-5W\}$ 时，选 $q_i=-2$；
    - 当 $\hat z\in\{-4W,-3W\}$ 时，选 $q_i=-1$；
    - 当 $\hat z\in\{-2W,-W,0\}$ 时，选 $q_i=0$；
    - 当 $\hat z\in\{W,2W\}$ 时，选 $q_i=1$；
    - 当 $\hat z\in\{3W,4W\}$ 时，选 $q_i=2$；
    - 当 $\hat z\ge5W$ 时，选 $q_i=3$。
- 当 $\frac52W\le B<3W$ 时：
    - 当 $\hat z\le-8W$ 时，选 $q_i=-3$；
    - 当 $\hat z\in\{-7W,-6W\}$ 时，选 $q_i=-2$；
    - 当 $\hat z\in\{-5W,-4W,-3W\}$ 时，选 $q_i=-1$；
    - 当 $\hat z\in\{-2W,-W,0\}$ 时，选 $q_i=0$；
    - 当 $\hat z\in\{W,2W,3W\}$ 时，选 $q_i=1$；
    - 当 $\hat z\in\{4W,5W\}$ 时，选 $q_i=2$；
    - 当 $\hat z\ge6W$ 时，选 $q_i=3$。
- 当 $3W\le B<4W$ 时：
    - 当 $\hat z\le-10W$ 时，选 $q_i=-3$；
    - 当 $\hat z\in\{-9W,-8W,-7W\}$ 时，选 $q_i=-2$；
    - 当 $\hat z\in\{-6W,-5W,-4W,-3W\}$ 时，选 $q_i=-1$；
    - 当 $\hat z\in\{-2W,-W,0\}$ 时，选 $q_i=0$；
    - 当 $\hat z\in\{W,2W,3W,4W\}$ 时，选 $q_i=1$；
    - 当 $\hat z\in\{5W,6W,7W\}$ 时，选 $q_i=2$；
    - 当 $\hat z\ge8W$ 时，选 $q_i=3$。

要验证这些阈值，只需将表中的 $\hat z$ 取值与状态范围 $z\in[-4B,4B)$ 一起代入 $z\in[\hat z,\hat z+2W)$，检查得到的实际 $z$ 是否包含在对应商位的合法范围 $[(q_i-1)B,(q_i+1)B)$ 内。例如在 $2W\le B<\frac52W$ 这一段，当 $\hat z\ge5W$ 时 $z\ge5W\ge2B$，同时状态保证 $z<4B$，正好落在 $q_i=3$ 的合法范围 $[2B,4B)$ 内；其余各行同理。

### 代码实现

radix-4 的商位选择依赖于 $B$ 所在的区间。一种做法是提前根据 $B$ 计算阈值；另一种是直接存储上面的 P-D 图，根据 $B$ 的第 $mBits-1$、$mBits-2$ 位和 6 位估计值 $\hat z/W$ 查表，得到 $-3$ 到 $3$ 中的一个商位。当年 Intel Pentium FDIV bug 就出在这张 P-D 查找表上，[有一些表项填了错误的值](https://daviddeley.com/pentbug/pentbug3.htm)，不过它采用的是 radix-4 的 $\{-2, -1, 0, 1, 2\}$ 这一组商。这里先采用第一种做法：在第一个状态根据 $B$ 的取值范围预先计算各商位的阈值并存入寄存器，之后直接与寄存器中的阈值比较：

```scala
  // Select the P-D threshold set from B's two fractional bits.  The six
  // thresholds are the h boundaries for choosing a digit >= -2, -1, 0, 1, 2
  // and 3 respectively.
  val bTop1 = step1.manBActual(fmt.mBits - 1)
  val bTop2 = step1.manBActual(fmt.mBits - 2)
  val thNeg2In = Wire(SInt(6.W))
  val thNeg1In = Wire(SInt(6.W))
  val th0In = Wire(SInt(6.W))
  val th1In = Wire(SInt(6.W))
  val th2In = Wire(SInt(6.W))
  val th3In = Wire(SInt(6.W))
  when(!bTop1 && !bTop2) {
    // Top fractional bits 00: B/W in [2, 2.5).
    // Thresholds: -6, -4, -2, 1, 3, 5.
    thNeg2In := (-6).S.pad(6)
    thNeg1In := (-4).S.pad(6)
    th0In := (-2).S.pad(6)
    th1In := (1).S.pad(6)
    th2In := (3).S.pad(6)
    th3In := (5).S.pad(6)
  }.elsewhen(!bTop1 && bTop2) {
    // Top fractional bits 01: B/W in [2.5, 3).
    // Thresholds: -7, -5, -2, 1, 4, 6.
    thNeg2In := (-7).S.pad(6)
    thNeg1In := (-5).S.pad(6)
    th0In := (-2).S.pad(6)
    th1In := (1).S.pad(6)
    th2In := (4).S.pad(6)
    th3In := (6).S.pad(6)
  }.otherwise {
    // Top fractional bits 1x: B/W in [3, 4).
    // Thresholds: -9, -6, -2, 1, 5, 8.
    thNeg2In := (-9).S.pad(6)
    thNeg1In := (-6).S.pad(6)
    th0In := (-2).S.pad(6)
    th1In := (1).S.pad(6)
    th2In := (5).S.pad(6)
    th3In := (8).S.pad(6)
  }
```

上述阈值均来自前面的推导。它们预先保存在寄存器中；每轮将 6 位估计值与这些阈值比较，选出相应商位以及下一轮余数的 carry-save 形式：

```scala
  /** Advance the carry-save radix-4 SRT recurrence by one digit.
    *
    * Returns the next carry-save residual and the quotient masks after
    * shifting in two quotient bits.
    */
  def srt4Step(
      sumIn: UInt,
      carryIn: UInt,
      posIn: UInt,
      negIn: UInt
  ): (UInt, UInt, UInt, UInt) = {
    // 6-bit estimate h of zhat/W, with z = 4R and W = 2^(mBits-1).
    // h = floor(sum/2^(mBits-3)) + floor(carry/2^(mBits-4)) modulo 64.
    val sumTop = sumIn(fmt.mBits + 2, fmt.mBits - 3)
    val carryTop = carryIn(fmt.mBits + 1, fmt.mBits - 4)
    val estimate = (sumTop +& carryTop)(5, 0).asSInt

    // CSA update operands for R' = 4R - d*B: 4*sum, 8*carry, and -d*B.
    val sumShift = Cat(sumIn(fmt.mBits, 0), 0.U(2.W))
    val sumShiftPlusOne = Cat(sumIn(fmt.mBits, 0), 1.U(2.W))
    val carryShift = Cat(carryIn(fmt.mBits - 1, 0), 0.U(3.W))
    val bU = manBReg.pad(fmt.mBits + 3)
    val b2U = Cat(bU(fmt.mBits + 1, 0), 0.U(1.W))
    val b3U = b3Reg

    // Precompute all seven CSA candidates in parallel with digit selection.
    val (sumP3, carryP3) = csa(sumShiftPlusOne, carryShift, ~b3U)
    val (sumP2, carryP2) = csa(sumShiftPlusOne, carryShift, ~b2U)
    val (sumP1, carryP1) = csa(sumShiftPlusOne, carryShift, ~bU)
    val (sumZ, carryZ) = csa(sumShift, carryShift, 0.U((fmt.mBits + 3).W))
    val (sumN1, carryN1) = csa(sumShift, carryShift, bU)
    val (sumN2, carryN2) = csa(sumShift, carryShift, b2U)
    val (sumN3, carryN3) = csa(sumShift, carryShift, b3U)

    // Monotonic "digit >= boundary" flags from the registered P-D
    // thresholds.  The thresholds themselves already include the B-region
    // selection and are ready from flops each cycle.
    val geNeg2 = estimate >= thNeg2Reg
    val geNeg1 = estimate >= thNeg1Reg
    val ge0 = estimate >= th0Reg
    val ge1 = estimate >= th1Reg
    val ge2 = estimate >= th2Reg
    val ge3 = estimate >= th3Reg

    val digitSel = Seq(
      ge3,
      ge2 && !ge3,
      ge1 && !ge2,
      ge0 && !ge1,
      geNeg1 && !ge0,
      geNeg2 && !geNeg1,
      !geNeg2
    )
    val candidateSums = Seq(sumP3, sumP2, sumP1, sumZ, sumN1, sumN2, sumN3)
    val candidateCarries = Seq(
      carryP3, carryP2, carryP1, carryZ, carryN1, carryN2, carryN3
    )
    val nextSum = Mux1H(digitSel, candidateSums)
    val nextCarry =
      Mux1H(digitSel, candidateCarries.map(_(fmt.mBits + 1, 0)))

    // Digit +3,+2,+1,0,-1,-2,-3 occupies two adjacent signed quotient bits.
    val posHigh = digitSel(0) || digitSel(1)
    val posLow = digitSel(0) || digitSel(2)
    val negHigh = digitSel(5) || digitSel(6)
    val negLow = digitSel(4) || digitSel(6)
    val nextPos = Cat(
      posIn(iterCycles * 2 - 2, 0),
      posHigh.asUInt,
      posLow.asUInt
    )
    val nextNeg = Cat(
      negIn(iterCycles * 2 - 2, 0),
      negHigh.asUInt,
      negLow.asUInt
    )
    (nextSum, nextCarry, nextPos, nextNeg)
  }
```

与多周期第二版不同，直接用一轮 radix-4 代替两轮级联的 radix-2 后，可能会多算出一位商。这没有关系，把多出的位并入 sticky 位即可：

```scala
      // Find the round bit at the original mBits precision in the extended
      // quotient.  When q0 == 1 the round bit is q(mBits + 1); when q0 == 0
      // it is q(mBits + 2).  All generated quotient bits below that round
      // bit, including extra bits beyond mBits + 2, fold into sticky.
      val roundPosQ0One = iterCycles * 2 - fmt.mBits - 1
      val roundPosQ0Zero = iterCycles * 2 - fmt.mBits - 2
      val roundBit = Mux(
        step3.msb,
        rawResMan(roundPosQ0One),
        rawResMan(roundPosQ0Zero)
      )
      val stickyBit = Mux(
        step3.msb,
        rawResMan(roundPosQ0One - 1, 0).orR || remainderNonZero,
        (if (roundPosQ0Zero == 0) false.B
         else rawResMan(roundPosQ0Zero - 1, 0).orR) || remainderNonZero
      )
```

多周期第三版与第二版的周期数相同，但实现 radix-4 SRT 为后续更高 radix 的实现打下了基础。

## 多周期第四版：级联 radix-4 和 radix-2 SRT

之前提到过，级联三轮 radix-2 SRT 乘法，会无法满足 2 GHz 的时序要求，那么，如果是级联 radix-4 和 radix-2 的 SRT，就可以实现了。这就是多周期的第四版。具体代码不列出来了，就是把多周期第三版的 radix-4 和多周期第一版的 radix-2 级联起来，算出来的多余的商 OR 进 sticky bit。直接给出结果：

|              | MCV1     | MCV2     | MCV3     | MCV4     |
|--------------|----------|----------|----------|----------|
| FP32 Area    | 186 um^2 | 213 um^2 | 229 um^2 | 268 um^2 |
| FP32 Latency | 0.46 ns  | 0.48 ns  | 0.48 ns  | 0.48 ns  |
| FP64 Area    | 387 um^2 | 437 um^2 | 481 um^2 | 575 um^2 |
| FP64 Latency | 0.49 ns  | 0.49 ns  | 0.48 ns  | 0.48 ns  |
| Radix        | 2        | 4        | 4        | 8        |

全都满足 2 GHz 的频率目标，所以主要就看面积和 Radix，多周期第四版进一步减少了周期数，代价是更多的面积。再看周期数：

| Version               | Radix    | FP32 Division                           | FP64 Division                           |
|-----------------------|----------|-----------------------------------------|-----------------------------------------|
| hardfloat small 1-bit | radix-2  | 1(special)/25(manA>=manB)/26(manA<manB) | 1(special)/54(manA>=manB)/55(manA<manB) |
| hardfloat small 2-bit | radix-4  | 1(special)/14(non-special)              | 1(special)/28(non-special)              |
| hardfloat F64         | N/A      | N/A                                     | 1(special)/18(non-special)              |
| fudian                | radix-16 | 3-11                                    | 3-18                                    |
| fpnew th 64 multi     | radix-16 | 6/7/12                                  | 6/7/19                                  |
| fpnew th 32           | radix-4  | 1/3/4/15/17                             | N/A                                     |
| our multicycle v1     | radix-2  | 26                                      | 55                                      |
| our multicycle v2/v3  | radix-4  | 14                                      | 28                                      |
| our multicycle v4     | radix-8  | 10                                      | 19                                      |

如果性能想要再进一步，级联两个 radix-4 SRT，FP64 下的延迟就达到了 0.59ns，无法满足 2 GHz 的时序要求，因此必须要寻求新的优化。

## 多周期第五版：级联两级 radix-4 SRT 并改进时序

如上面所述，想进一步提高到 radix-16，仅靠级联两个 radix-4 SRT 仍达不到 2 GHz 的频率要求，需要缩短关键路径的延迟。按论文 [SRT Division Architectures and Implementations](https://ieeexplore.ieee.org/document/614875/) 的分类，这属于 Overlapped remainder formation（重叠余数生成）的方式。图中 QSLC 是商选择逻辑（quotient selection logic），根据余数的高几位选择商位。图片取自论文 Figure 4：

![直接级联两级 radix-4 SRT：两轮 QSLC 与 MUX 串在关键路径上](./write-a-fpu-fdiv-srt-radix16-cascaded.png)

可以看到，直接级联两级 radix-4 SRT 时，两轮 QSLC+MUX 串在同一条关键路径上，达不到时序要求。因此，多周期第五版采用论文 Figure 3 的设计：

![级联两级 radix-4 SRT 的改进结构：并行枚举第一轮商位并预计算第二轮商位](./write-a-fpu-fdiv-srt-radix16-speculative.png)

它的思路是这样的：

1. 首先看左侧：
    1. 枚举第一轮 radix-4 的 7 种商位选择。每种商位各配一个 CSA，算出对应的 $4s_j-q_iB$ 的 carry-save 形式，得到 7 个候选余数；对每个候选余数各用一个 QSLC，求出第二轮对应的商位，共得到 7 个候选商位。这 7 个 CSA 只需计算参与后续 QSLC 的最高 6 位，低位不必计算。
    2. 与此同时，第一轮的 QSLC 根据当前余数算出第一轮实际采用的商位 $q_i$，再用它控制一个 MUX，从上述 7 个第二轮候选商位中选出实际的 $q_{i+1}$。
2. 再看右侧的数据通路：
    1. 先用第一轮 QSLC 算出的 $q_i$ 选择 $q_iB$，送入一个 CSA，算出第一轮的实际余数。
    2. 再用第二轮商位 $q_{i+1}$ 选择 $q_{i+1}B$，送入另一个 CSA，算出第二轮的实际余数并输出。

这里的核心是：通过复制多份 CSA 和 QSLC，并行枚举第一轮的所有可能，对每种可能提前算出第二轮商位；同时计算第一轮的实际商位，再用它从这些候选的第二轮商位中选出真正要用的那个。

对应的代码如下。

首先枚举第一轮 radix-4 的 7 种商位选择，得到 7 个候选余数；它们只需计算参与下一级 QSLC 的最高 6 位：

```scala
  val candidateTops = srt4CandidateTops(sumReg, carryReg)
```

接着对这 7 组候选高位分别做一次 QSLC，得到 7 个第二轮候选商位：

```scala
  val sel2Candidates = candidateTops.map { case (s, c) =>
    srt4DigitSelectFromTops(s, c)
  }
```

与此同时，第一轮 QSLC 根据当前余数算出实际采用的商位 $q_i$：

```scala
  val sel1 = srt4DigitSelect(sumReg, carryReg)
```

再用它控制一个 MUX，从上述 7 个候选商位中选出实际的 $q_{i+1}$：

```scala
  val sel1Bits = (0 until 7).map(i => sel1(i))
  val sel2 = Mux1H(sel1Bits, sel2Candidates)
```

至此两轮商位都已确定，最后用两级 CSA 计算完整的余数：

```scala
  val (sum1, carry1) = srt4Update(sumReg, carryReg, sel1)
  val (nextSum, nextCarry) = srt4Update(sum1, carry1, sel2)
```

各版本的面积和延迟如下：

|              | MCV1     | MCV2     | MCV3     | MCV4     | MCV5     |
|--------------|----------|----------|----------|----------|----------|
| FP32 Area    | 186 um^2 | 213 um^2 | 229 um^2 | 268 um^2 | 309 um^2 |
| FP32 Latency | 0.46 ns  | 0.48 ns  | 0.48 ns  | 0.48 ns  | 0.48 ns  |
| FP64 Area    | 387 um^2 | 437 um^2 | 481 um^2 | 575 um^2 | 611 um^2 |
| FP64 Latency | 0.49 ns  | 0.49 ns  | 0.48 ns  | 0.48 ns  | 0.49 ns  |
| Radix        | 2        | 4        | 4        | 8        | 16       |

所有版本都满足 2 GHz 的频率目标，因此主要权衡的是面积和 Radix。多周期第五版以更大的面积为代价，换来了更少的周期数：

| Version               | Radix    | FP32 Division                           | FP64 Division                           |
|-----------------------|----------|-----------------------------------------|-----------------------------------------|
| hardfloat small 1-bit | radix-2  | 1(special)/25(manA>=manB)/26(manA<manB) | 1(special)/54(manA>=manB)/55(manA<manB) |
| hardfloat small 2-bit | radix-4  | 1(special)/14(non-special)              | 1(special)/28(non-special)              |
| hardfloat F64         | N/A      | N/A                                     | 1(special)/18(non-special)              |
| fudian                | radix-16 | 3-11                                    | 3-18                                    |
| fpnew th 64 multi     | radix-16 | 6/7/12                                  | 6/7/19                                  |
| fpnew th 32           | radix-4  | 1/3/4/15/17                             | N/A                                     |
| our multicycle v1     | radix-2  | 26                                      | 55                                      |
| our multicycle v2/v3  | radix-4  | 14                                      | 28                                      |
| our multicycle v4     | radix-8  | 10                                      | 19                                      |
| our multicycle v5     | radix-16 | 8                                       | 15                                      |

## 小结

到这里，这篇《动手写一个 FPU（3）》就结束了。我们先后尝试了七个组合逻辑版本和五个多周期版本，最终实现了一个符合 IEEE 754 的浮点除法单元。

浮点除法与浮点乘法、加法不同，它需要多轮迭代。如果不复用组合逻辑，面积开销会非常大；因此许多实现都采用多周期结构，代价是延迟较高、吞吐率较低。希望这篇文章能帮助读者理解计算机中的浮点运算到底是如何实现的。

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)
- [Computer Arithmetic: Algorithms and Hardware Designs presentation](https://web.ece.ucsb.edu/~parhami/pres_folder/f31-book-arith-pres-pt4.pdf)
- [SRT Division Architectures and Implementations](https://ieeexplore.ieee.org/document/614875/)

这里用到的一些实现和优化，参考了上述文档。


