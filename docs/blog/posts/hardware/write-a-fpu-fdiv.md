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

这样多轮下来，就可以得到商的每一位。由于结果也需要 mBits+1 位的有效数字，至少也需要 mBits+1 轮，给出 mBits+1 位的商。但是，在 manAActual < manBActual 的情况下，会出现商的最高位是 0 的情况，比如 `1.01 / 1.10 = 0.xx`，但可以保证的是，这种情况下第二轮的商肯定是 1，因为 manAActual 乘二以后，肯定会比 manBActual 更大。此时，商就要重新 normalize，因此需要多循环一轮，得到 mBits+2 位的商。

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

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。


