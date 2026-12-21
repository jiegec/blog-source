---
layout: post
date: 2026-12-04
tags: [fp,fpu,ieee754,fmul,write-a-fpu]
categories:
    - hardware
---

# 动手写一个 FPU（1）：浮点乘法单元

## 前言

最近研究了一些浮点计算硬件（[链接 1](https://jia.je/kb/hardware/nvidia_tensor_core.html)，[链接 2](https://jia.je/kb/hardware/fp_rounding.html)，[链接 3](https://jia.je/kb/hardware/gpgpu.html)），却发现自己对 FPU 到底做了哪些事、硬件具体又是如何实现和优化的，并不十分清楚。于是决定自己动手写一个 FPU，从无到有，再一步步优化。

<!-- more -->

这个系列第一篇的目标，是实现一个符合 IEEE 754 标准的浮点乘法单元。

同系列的三篇博客：

- [动手写一个 FPU（1）：浮点乘法单元](./write-a-fpu-fmul.md)
- [动手写一个 FPU（2）：浮点加法单元](./write-a-fpu-fadd.md)
- [动手写一个 FPU（3）：浮点除法单元](./write-a-fpu-fdiv.md)

## IEEE 754

先快速回顾一下 IEEE 754 对浮点格式和运算的规定。这里只讨论二进制浮点，不涉及十进制浮点。浮点数由三个部分组成：sign、exponent 和 mantissa（标准里的叫法是 significand；这里统一用 mantissa，缩写为 man，以免与 sign 混淆）。常见浮点格式各字段的位数如下（Sign-Exp-Man，均指字段位数）：

- FP64: 1-11-52
- FP32: 1-8-23
- TF32: 1-8-10
- FP16: 1-5-10
- BF16: 1-8-7

Exponent 采用移码，Bias 等于 `2^(eBits-1) - 1`。以 FP32 为例，Bias 就是 `2^7 - 1 = 127`。

浮点数分为如下五类：

- Zero：Exp 和 Man 全为零，有正零和负零。
- Normal：Exp 在 `[1, 2^eBits - 2]` 内，减去 Bias 后对应的实际指数在 `[2 - 2^(eBits - 1), 2^(eBits - 1) - 1]` 内，比如 FP32 的实际指数范围就是 `[-126, 127]`；Man 带有隐含的前导 1，即 `1.Man * 2^Exp`。
- Subnormal：Exp 字段全为零，但实际表示的 Exp 是 `2 - 2^(eBits - 1)`，也就是 Normal 范围内最小的 Exp（FP32 为 -126）；Man 没有隐含的前导 1，即 `0.Man * 2^Exp`。
- Infinity：Exp 为全一，即 `2^eBits - 1`，且 Man 全零，有正无穷和负无穷。
- NaN：Exp 为全一，即 `2^eBits - 1`，且 Man 非零，分为 quiet NaN 和 signaling NaN。

计算时，先按无限精度求出结果，再舍入到目标格式能表示的浮点数上。rounding mode 有以下几种：

- roundTiesToEven：舍入到最近的浮点数；如果到两个浮点数的距离相同，就选 mantissa 为偶数的那一个。
- roundTiesToAway：舍入到最近的浮点数；如果到两个浮点数的距离相同，就选 mantissa 更大的那一个。
- roundTowardPositive：向正无穷方向舍入。
- roundTowardNegative：向负无穷方向舍入。
- roundTowardZero：向零舍入。

对于二进制浮点，roundTiesToAway 可以不实现，其余四种都必须实现。

运算时还会产生五种 exception flag：

- invalid：运算不合法。
- division by zero：除零。
- overflow：结果太大，无法用 normal 表示。
- underflow：结果太小，无法用 normal 表示（一般也把这个条件称为 tiny），并且无法精确表示。
- inexact：结果无法精确表示，也就是说出现了误差；出现 overflow 时也算。

其中，由于历史原因，underflow 的判定有两种不同的做法（即 tininess before/after rounding）：

- 在舍入之前判定（ARM/PowerPC/SPARC）：看舍入之前结果的量级，决定是否产生 underflow。
- 在舍入之后判定（x86/RISC-V/MIPS/LoongArch）：先把结果舍入到目标格式，再看舍入后的结果是否落在 normal 范围之外。

两种做法在一些边界情况下会给出不同的结果。

到这里，背景知识就介绍得差不多了，接下来开始动手实现浮点乘法单元。

## 浮点乘法原理

先分析一下浮点乘法要做什么。从最简单的情况开始：两个 normal 浮点数相乘，以 bf16 为例，可以写成：

```
  1.aaaaaaa x 2^expA
x 1.bbbbbbb x 2^expB
-------------------------------
 cc.cccccccccccccc x 2^(expA+expB)
```

可见，乘法就是把带有隐含前导 1 的尾数相乘，再把指数相加。但这样得到的结果还不能直接存下来，原因有两个。

首先，小数点前可能有一位（比如 1.0 x 1.1 = 1.1），也可能有两位（比如 1.1 x 1.1 = 10.01）；如果是后者，重新规格化时还得整体右移一位，同时指数加一。

其次，尾数太长，超出了目标格式能保存的范围，必须舍入。舍入之前，要先根据乘积的情况，确定最低位应该保留到哪一位：

```
Case 1:
 1.cccccccccccccc x 2^(expA+expB)
         ^1234567 

Case 2:
1c.cccccccccccccc x 2^(expA+expB)
normalize to ->
1.ccccccccccccccc x 2^(expA+expB+1)
        ^12345678
```

图中用 `^` 标出的是结果尾数的最低位。两种情况下被舍掉的位数不同：第一种情况小数点前没有进位，舍去最低 7 位；第二种情况小数点前出现了进位，舍去最低 8 位。

为什么具体舍掉的是哪几位这么重要？回忆一下 rounding mode，看看要实现它们需要做哪些判断：

- round toward zero：最简单的模式，直接把多余的位截掉，不需要看被舍去的部分是多少。
- round toward positive/negative：这两种比较简单，只需要看被舍去的部分是否为零。以 round toward positive 为例：如果被舍去的部分全为零，说明结果精确，尾数不变；如果非零，说明结果介于两个相邻浮点数之间，此时要根据结果的符号位决定尾数是否加一，即正数加一，负数不变。
- round to nearest, ties to even/away：这两种最复杂，需要区分三种情况：
    - 比 1/2 小：以 Case 1 被舍去的 7 位 `ccccccc` 为例，也就是小于 `0b1000000`，此时尾数不变。
    - 比 1/2 大：以 Case 1 被舍去的 7 位 `ccccccc` 为例，也就是大于 `0b1000000`，此时尾数加一。
    - 刚好等于 1/2：以 Case 1 被舍去的 7 位 `ccccccc` 为例，也就是恰好等于 `0b1000000`；此时舍入到 even（让 `^` 指向的那一位变成 0）或 away（尾数加一）。

所以核心是：先看被舍去部分的最高位，判断它是否小于 1/2；若最高位为 1，再看其余位是否全为零，从而区分恰好等于 1/2 和大于 1/2。两个 Case 被舍去的部分不同，需要判断的位也就不同。

## 第一版：仅支持 normal 浮点和 round toward zero

接下来用 Chisel 编写第一版浮点乘法单元。这一版非常简单：只接受 normal 范围的输入，假设结果也落在 normal 范围内，只实现 round toward zero 模式，也不计算 flags。需要做的事情是：

1. 解析输入信号，拆分出 sign、exp 和 man。
2. 从 exp 中减去 bias，还原出实际指数；补回 man 隐含的前导 1；对两个尾数求积，同时计算 exp 之和。
3. 根据乘法是否产生进位，判断属于 Case 1 还是 Case 2，取出结果尾数对应的那一段。
4. 把结果重新打包成 sign、exp 和 man 格式。

先来看第一部分：解析输入，恢复 exp 和 man。

```scala
  val step1 = prefix("step1") {
    new {
      // Split the operands into sign, exponent, and mantissa.
      val (signA, expA, manA) = fmt.decompose(io.a)
      val (signB, expB, manB) = fmt.decompose(io.b)

      // Convert the biased exponent field to an unbiased exponent.
      // expAActual/expBActual: SInt(eBits), range [eMin, eMax] =
      // [1 - bias, bias] for normal inputs.  For fp32: 8 bits, [-126, 127].
      val expAActual = expA.asSInt - fmt.bias.S
      val expBActual = expB.asSInt - fmt.bias.S

      // Restore the implicit leading one.  manAActual is mBits + 1 bits and
      // lies in [2^mBits, 2^(mBits + 1)).
      val manAActual = manA + (1 << fmt.mBits).U
      val manBActual = manB + (1 << fmt.mBits).U

      // Result sign.
      val resSign = signA ^ signB
    }
  }
```

为了支持多种浮点格式，代码里用到的各种宽度都由浮点格式动态推导出来：

```scala
final case class FloatFmt(
    name: String,
    width: Int,
    eBits: Int,
    mBits: Int
) {

  /** Exponent bias. */
  def bias: Int = (1 << (eBits - 1)) - 1

  /** Smallest unbiased exponent of a normal number. */
  def eMin: Int = 1 - bias

  /** Largest unbiased exponent of a normal number. */
  def eMax: Int = bias

  /** Split a raw bit pattern into (sign, exponent, mantissa).
    *
    * The fields are 1, eBits, and mBits bits wide. Any low padding bits (13
    * bits for tf32) are discarded.
    */
  def decompose(raw: UInt): (UInt, UInt, UInt) = {
    assert(raw.getWidth == width)
    val sign = raw(width - 1)
    val exp = raw(width - 2, width - 1 - eBits)
    val man = raw(width - 2 - eBits, width - 1 - eBits - mBits)
    (sign, exp, man)
  }

  /** Pack (sign, exponent, mantissa) into a raw bit pattern.
    *
    * Any low padding bits are set to zero (13 bits for tf32).
    */
  def compose(sign: UInt, exp: UInt, man: UInt): UInt = {
    assert(sign.getWidth == 1)
    assert(exp.getWidth == eBits)
    assert(man.getWidth == mBits)
    Cat(sign, exp, man, 0.U((width - 1 - eBits - mBits).W))
  }
}
```

有了这个定义，就可以很容易地支持各种浮点格式，比如：

```scala
object FloatFmt {
  val fp32 = FloatFmt("fp32", 32, 8, 23)
  val tf32 = FloatFmt("tf32", 32, 8, 10)
  val fp16 = FloatFmt("fp16", 16, 5, 10)
  val bf16 = FloatFmt("bf16", 16, 8, 7)
}
```

回到乘法实现。第二步做尾数乘法和指数加法：

```scala
  val step2 = prefix("step2") {
    new {
      // Multiply the mantissas (including the hidden one).  mul is 2*mBits + 2
      // bits wide and lies in [2^(2*mBits), 2^(2*mBits + 2)).
      val mul = step1.manAActual * step1.manBActual
      // Add the unbiased exponents.  +& preserves the carry.
      // expMul: eBits + 1 signed bits; normal inputs use
      // [2*eMin, 2*eMax] (fp32: 9 bits, [-252, 254]).
      val expMul = Wire(SInt((fmt.eBits + 1).W))
      expMul := step1.expAActual +& step1.expBActual
    }
  }
```

接下来要区分两种 Case：先看乘积的最高位（第 `2 * mBits + 1` 位）判断是否产生进位，再把紧跟在最高位 1 后面的 mBits 位取出作为结果尾数，指数也做相应调整。由于采用 round toward zero (RTZ)，不需要关心被舍去的部分是多少。

```scala
  val step3 = prefix("step3") {
    new {
      // Normalize the product into [1, 2).
      //
      // If the product is in [2, 4), the carry bit is set: shift right by one
      // (dropping the low bit is okay for RTZ) and increment the exponent.
      //
      // Example with mBits = 2: 1.10b * 1.10b = 10.01b.
      // mul = 0b110 * 0b110 = 0b100100, carry = mul[5] = 1,
      // mulAdj = mul[5:1] = 0b10010, expMulAdj = expMul + 1.
      val carry = step2.mul(fmt.mBits * 2 + 1)
      // mulAdj: 2*mBits + 1 bits, including the leading one.  It is
      // mul[2*mBits + 1 : 1] when carry == 1 and mul[2*mBits : 0] otherwise.
      val mulAdj = Mux(
        carry,
        step2.mul(fmt.mBits * 2 + 1, 1),
        step2.mul(fmt.mBits * 2, 0)
      )
      // expMulAdj: eBits + 1 signed bits; range [2*eMin, 2*eMax + 1]
      // = [2 - 2*bias, 2*bias + 1] (fp32: [-252, 255]).
      // Underflow/overflow are ignored.
      val expMulAdj = Mux(carry, step2.expMul + 1.S, step2.expMul)

      // RTZ: drop the leading one and all bits below the result mantissa.
      // resMan is mBits, mulAdj[2*mBits - 1 : mBits].
      //
      // Example with mBits = 2: 1.10b * 1.00b = 1.10b.
      // mul = 0b11000, so resMan = mulAdj[3:2] = 0b10.
      val resMan = mulAdj(fmt.mBits * 2 - 1, fmt.mBits)
    }
  }
```

最后一步，把 bias 加回 exp，再拼装成浮点数：

```scala
  val step4 = prefix("step4") {
    new {
      // Add the bias and pack the result.  resExp is eBits + 1 signed bits;
      // for a normal result the biased exponent is in [1, 2*bias]
      // (fp32: [1, 254]).
      val resExp = step3.expMulAdj + fmt.bias.S

      io.res := fmt.compose(
        step1.resSign,
        // Keep the low eBits bits as the exponent field; results outside the
        // normal range are not handled here.
        resExp.asUInt(fmt.eBits - 1, 0),
        step3.resMan
      )

      // Not implemented.
      io.flags := FloatFlags.zero
    }
  }
```

这样，第一版浮点乘法单元就完成了。

## 第二版：给第一版增加 rounding mode 支持

### Round bit 和 sticky bit

接下来进入第二版：在第一版的基础上增加 rounding mode 支持。

前面提到，为了实现舍入，需要判断被舍去的部分等于零、小于 1/2、恰好等于 1/2，还是大于 1/2（在 1/2 和 1 之间）。一个简单的做法是，直接拿被舍去的部分和 0、1/2 对应的值做比较。以上面 bf16 的 Case 1 为例，被舍去的是 7 位 `ccccccc`，比较结果就是：

- 等于零：`ccccccc == 0b0000000`
- 小于 1/2：`ccccccc < 0b1000000`
- 恰好等于 1/2：`ccccccc == 0b1000000`
- 在 1/2 到 1 之间：`ccccccc > 0b1000000`

这样做当然可行，但有更巧妙的做法，后面会逐渐看到它的好处。具体来说，定义 round bit 为被舍去部分的最高位（对应 1/2），定义 sticky bit 为其余被舍去位的按位或（对应 1/4、1/8 等）。重新审视上面的几个判断条件，就可以简化为：

- 等于零：`ccccccc == 0b0000000`，等价于 `!roundBit && !stickyBit`，即最高位和其余位都是 0
- 小于 1/2：`ccccccc < 0b1000000`，等价于 `!roundBit`，即最高位是 0
- 恰好等于 1/2：`ccccccc == 0b1000000`，等价于 `roundBit && !stickyBit`，即最高位是 1，且其余位都是 0
- 在 1/2 到 1 之间：`ccccccc > 0b1000000`，等价于 `roundBit && stickyBit`，即最高位是 1，且其余位至少有一个 1

有了 round bit 和 sticky bit，再结合尾数的最低位 lsb 和符号位 sign，就可以得到各种 rounding mode 下尾数是否要加一的判断：

1. round toward negative：如果 sign 是 1（负数），在被舍去的部分非零时加一；如果 sign 是 0（正数），尾数不变；合起来就是 `signBit && (roundBit || stickyBit)`。
2. round toward positive：如果 sign 是 0（正数），在被舍去的部分非零时加一；如果 sign 是 1（负数），尾数不变；合起来就是 `!signBit && (roundBit || stickyBit)`。
3. round toward zero：尾数不变，即 `false`。
4. round to nearest, ties to away：如果小于 1/2，尾数不变；如果大于或等于 1/2，尾数加一；合起来就是 `roundBit`。
5. round to nearest, ties to even：如果小于 1/2，尾数不变；如果等于 1/2，在 lsb 是 1 时加一；如果大于 1/2，尾数加一；合起来就是 `roundBit && (stickyBit || lsb)`。

### 计算 rounding

把它封装成一个函数，就得到了下面的代码：

```scala
  /** Decide whether to add one to the truncated mantissa.
    *
    * `roundBit` is the first discarded bit (1/2 LSB), `stickyBit` is the OR of
    * the remaining discarded bits, and `lsb` is the LSB of the truncated
    * mantissa. RNE uses all three; RNA ignores `lsb` and rounds a tie away from
    * zero; the directed modes only need sign, round, and sticky.
    */
  def roundingLogic(
      roundingMode: RoundingMode.Type,
      sign: UInt,
      roundBit: Bool,
      stickyBit: Bool,
      lsb: Bool
  ): Bool = {
    assert(sign.getWidth == 1)
    // Categorize the dropped remainder once for all rounding modes.
    // Discarded bits are non-zero.
    val nonZero = roundBit || stickyBit
    // Exactly 1/2 LSB.
    val exactHalf = roundBit && !stickyBit
    // Below 1/2 LSB.
    val lessThanHalf = !roundBit

    val increment = Wire(Bool())
    when(roundingMode === RoundingMode.RDN) {
      // Toward negative infinity.
      when(sign(0)) {
        // Negative result: increment if any dropped bit is set.
        increment := nonZero
      }.otherwise {
        // Positive result: truncate.
        increment := false.B
      }
    }.elsewhen(roundingMode === RoundingMode.RUP) {
      // Toward positive infinity.
      when(sign(0)) {
        // Negative result: truncate.
        increment := false.B
      }.otherwise {
        // Positive result: increment if any dropped bit is set.
        increment := nonZero
      }
    }.elsewhen(roundingMode === RoundingMode.RTZ) {
      // Toward zero: always truncate.
      increment := false.B
    }.elsewhen(roundingMode === RoundingMode.RNA) {
      // Round to nearest, ties away from zero.
      when(lessThanHalf) {
        // Below half: truncate.
        increment := false.B
      }.otherwise {
        // Exact half or above: increment.
        increment := true.B
      }
    }.otherwise {
      // Round to nearest, ties to even.
      when(lessThanHalf) {
        // Below half: truncate.
        increment := false.B
      }.elsewhen(exactHalf) {
        // Exactly half: increment only when the kept LSB is odd.
        increment := lsb
      }.otherwise {
        // Above half: increment.
        increment := true.B
      }
    }
    increment
  }
```

### 在第一版基础上修改

有了这个函数之后，就可以改造第一版的浮点乘法单元了。先看第三步：原来只根据进位情况截取结果尾数，现在还需要计算被舍去部分的 round bit 和 sticky bit：

```scala
  val step3 = prefix("step3") {
    new {
      // Normalize the product into [1, 2) and extract the result mantissa
      // and RS bits.  carry = mul[2*mBits + 1] is set when the product is in
      // [2, 4).
      val carry = step2.mul(fmt.mBits * 2 + 1)
      // resMan: mBits, without the implicit leading one.
      val resMan = Wire(UInt(fmt.mBits.W))
      // expMulAdj: SInt(eBits + 1); normal inputs use [2*eMin, 2*eMax+1].
      val expMulAdj = Wire(SInt((fmt.eBits + 1).W))

      // RS: roundBit is the first discarded bit (1/2 LSB); stickyBit is the
      // OR of all remaining discarded bits.  This is sufficient for all five
      // rounding modes.
      // carry == 1: resMan = mul[2*mBits : mBits+1] (mBits bits),
      //             round = mul[mBits], sticky = mul[mBits-1 : 0].orR.
      // carry == 0: resMan = mul[2*mBits-1 : mBits] (mBits bits),
      //             round = mul[mBits-1], sticky = mul[mBits-2 : 0].orR.
      val roundBit = Wire(Bool())
      val stickyBit = Wire(Bool())

      when(carry) {
        // Product in [2, 4): drop the leading one and keep the next mBits.
        resMan := step2.mul(fmt.mBits * 2, fmt.mBits + 1)
        roundBit := step2.mul(fmt.mBits)
        stickyBit := step2.mul(fmt.mBits - 1, 0).orR
        expMulAdj := step2.expMul + 1.S
      }.otherwise {
        // Product in [1, 2): keep the leading one and the next mBits.
        resMan := step2.mul(fmt.mBits * 2 - 1, fmt.mBits)
        roundBit := step2.mul(fmt.mBits - 1)
        stickyBit := step2.mul(fmt.mBits - 2, 0).orR
        expMulAdj := step2.expMul
      }
    }
  }
```

接着新增第四步：用上面实现的舍入判断函数，判断尾数是否需要加一：

```scala
  val step4 = prefix("step4") {
    new {
      // Decide whether to increment the truncated mantissa.  The increment can
      // carry into the exponent; the bit shifted out during normalization is
      // already included in the RS bits above.
      val increment = Common.roundingLogic(
        io.roundingMode,
        step1.resSign,
        step3.roundBit,
        step3.stickyBit,
        step3.resMan(0)
      )
    }
  }
```

最后一步给尾数加一。但这里有个问题：加一后可能向整数部分进位，比如：

```
  1.1111111
+ 0.0000001
-----------
 10.0000000
```

发生进位时，指数还需要再加一。最终的第五步如下：

```scala
  val step5 = prefix("step5") {
    new {
      // Add the rounding increment; it may carry out of the mantissa
      // (e.g. 11...11 + 1 = 10...00).  Use +& for the extra carry bit.
      // resManAfterPlus: mBits + 1 bits; carryAfterPlus is bit mBits.
      val resManAfterPlus =
        Mux(
          step4.increment,
          step3.resMan +& 1.U,
          step3.resMan
        )
      val carryAfterPlus = resManAfterPlus(fmt.mBits)

      // On carry, increment the exponent and clear the mantissa.
      val expMulAdjAfterPlus =
        Mux(
          carryAfterPlus,
          step3.expMulAdj + 1.S,
          step3.expMulAdj
        )
      val resManFinal =
        Mux(carryAfterPlus, 0.U, resManAfterPlus(fmt.mBits - 1, 0))

      // Add the bias and pack the result.
      // resExp: SInt(eBits + 1); supported normal results are [1, 2*bias]
      // (fp32: [1, 254]).  Keep the low eBits bits as the exponent field;
      // out-of-range results (overflow) are ignored.
      val resExp = expMulAdjAfterPlus + fmt.bias.S

      io.res := fmt.compose(
        step1.resSign,
        resExp.asUInt(fmt.eBits - 1, 0),
        resManFinal
      )

      // Not implemented.
      io.flags := FloatFlags.zero
    }
  }
```

这样，第二版就完成了：它在第一版的基础上支持了全部五种 rounding mode。

## 第三版：给第二版增加 subnormal 支持

### 识别 subnormal 输入

前两个版本都只支持 normal 浮点数，第三版引入 subnormal 支持。subnormal 的特点是 exp 固定为 eMin，也就是 1 - bias，尾数没有隐含的前导 1，而是 `0.Man`。为了支持 subnormal，首先要检测输入的类型：

```scala
  /** Classify a value from its (exponent, mantissa) fields.
    *
    * @return
    *   (isZero, isSubnormal, isInf, isNaN, isQNaN, isSNaN)
    */
  def classify(exp: UInt, man: UInt): (Bool, Bool, Bool, Bool, Bool, Bool) = {
    assert(exp.getWidth == eBits)
    assert(man.getWidth == mBits)
    val isZero = exp === 0.U && man === 0.U
    val isSubnormal = exp === 0.U && man =/= 0.U
    val isInf = exp === ((1 << eBits) - 1).U && man === 0.U
    val isNaN = exp === ((1 << eBits) - 1).U && man =/= 0.U
    val isQNaN = isNaN && man(mBits - 1) === 1.U
    val isSNaN = isNaN && man(mBits - 1) === 0.U
    (isZero, isSubnormal, isInf, isNaN, isQNaN, isSNaN)
  }
```

考虑到后面还要支持 zero、infinity 和 NaN，这里就顺带把它们一并检测了。有了这些检测，就能知道哪些输入是 subnormal。

### 规格化 subnormal 输入

接下来想想怎么处理 subnormal。已有的代码都假设 normal 的尾数带有隐含的前导 1，也就是最高位固定为 1，因此后续判断进位时只有两种情况。但如果是 normal 乘 subnormal，乘积里最高位的 1 可能出现在很多位置。这里先用一个简单的做法：把 subnormal 转成 `1.xxx` 的形式，也就是找到最高的 1，把它左移对齐到最高位，同时调整指数。需要注意的是，这样得到的指数可能超出 eBits 位能表示的范围，需要多加一位来表示。

改写第二版的 step1 代码：

```scala
  val step1 = prefix("step1") {
    new {
      // Split the operands into sign, exponent, and mantissa.
      val (signA, expA, manA) = fmt.decompose(io.a)
      val (signB, expB, manB) = fmt.decompose(io.b)

      // Classify the operands.  The Inf/NaN flags are not used yet.
      val (isZeroA, isSubnormalA, isInfA, isNaNA, isQNaNA, isSNaNA) =
        fmt.classify(expA, manA)
      val (isZeroB, isSubnormalB, isInfB, isNaNB, isQNaNB, isSNaNB) =
        fmt.classify(expB, manB)

      // Convert the exponent field to an unbiased exponent.  Subnormals use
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
      // bit reaches bit mBits.  manLeftShift has log2Ceil(mBits + 1) bits;
      // the logic assigns 0..mBits (fp32: 5 bits, values 0..23).
      def normalizeSubnormal(man: UInt, exp: SInt): (UInt, SInt) = {
        val manLeftShift = WireInit(0.U(log2Ceil(fmt.mBits + 1).W))
        for (i <- 0 until fmt.mBits) {
          when(man(i) === 1.U) {
            // Later assignments win, so the highest set bit determines the
            // shift.  Bit i moves to bit mBits after shifting by mBits - i.
            manLeftShift := (fmt.mBits - i).U
          }
        }

        // Normalize the mantissa and adjust the exponent.
        // resMan: mBits + 1; resExp: SInt(eBits + 1), range
        // [eMin - mBits, eMax] (fp32: 9 bits, [-149, 127]).
        val resMan = (man << manLeftShift)(fmt.mBits, 0)
        // The smallest fp32 subnormal is 1 - bias - mBits = -149, which fits
        // eBits+1 signed bits.  Zero-extend to eBits+1 bits first, so
        // the subtraction itself cannot overflow.
        val resExp = exp - manLeftShift.pad(fmt.eBits + 1).asSInt
        (resMan, resExp)
      }

      val (manANormal, expANormal) = normalizeSubnormal(manA, expAUnbiased)
      val (manBNormal, expBNormal) = normalizeSubnormal(manB, expBUnbiased)

      // Use the normalized subnormal mantissa, or restore the implicit leading
      // one for normal inputs.  manAActual is mBits + 1 bits.
      // expAActual is SInt(eBits + 1); normal inputs are in [eMin, eMax],
      // subnormals in [eMin - mBits, eMin].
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

同理，step2 和 step3 中指数的位宽也要相应加宽到 eBits + 2，以容纳范围更大的指数之和：

```scala
  val step2 = prefix("step2") {
    new {
      // Multiply the mantissas (including the hidden one).  mul is 2*mBits + 2
      // bits wide and lies in [2^(2*mBits), 2^(2*mBits + 2)).
      val mul = step1.manAActual * step1.manBActual
      // Unbiased product exponent.
      // The smallest subnormal input is 2^(1 - bias - mBits), so the product
      // exponent can be as low as 2 * (1 - bias - mBits).  It fits in
      // eBits + 2 signed bits (fp32: -298, 10 bits).  Normal inputs use
      // [2*eMin, 2*eMax]; subnormals extend this to [2*(eMin - mBits),
      // 2*eMax].
      val expMul = Wire(SInt((fmt.eBits + 2).W))
      expMul := step1.expAActual +& step1.expBActual
    }
  }

  val step3 = prefix("step3") {
    new {
      // Normalize the product into [1, 2).
      // If the product is in [2, 4), carry is set: shift right by one and
      // increment the exponent.  If it is in [1, 2), the exponent remains.
      //
      // Example with mBits = 2: 1.1b * 1.1b = 10.01b.
      // mul = 0b110 * 0b110 = 0b100100, carry = mul[5] = 1,
      // expMulAdj = expMul + 1.
      val carry = step2.mul(fmt.mBits * 2 + 1)
      // resMan: mBits, without the implicit leading one.
      val resMan = Wire(UInt(fmt.mBits.W))
      // expMulAdj: SInt(eBits + 2).  Normal inputs use [2*eMin, 2*eMax+1];
      // subnormal inputs extend the low end to 2*(eMin - mBits).
      val expMulAdj = Wire(SInt((fmt.eBits + 2).W))

      // RS: roundBit is the first discarded bit (1/2 LSB); stickyBit is the
      // OR of all remaining discarded bits.  This is sufficient for all five
      // rounding modes.
      // carry == 1: resMan = mul[2*mBits : mBits+1] (mBits bits),
      //             round = mul[mBits], sticky = mul[mBits-1 : 0].orR.
      // carry == 0: resMan = mul[2*mBits-1 : mBits] (mBits bits),
      //             round = mul[mBits-1], sticky = mul[mBits-2 : 0].orR.
      val roundBit = Wire(Bool())
      val stickyBit = Wire(Bool())

      when(carry) {
        // Product in [2, 4): drop the leading one and keep the next mBits.
        resMan := step2.mul(fmt.mBits * 2, fmt.mBits + 1)
        roundBit := step2.mul(fmt.mBits)
        stickyBit := step2.mul(fmt.mBits - 1, 0).orR
        expMulAdj := step2.expMul + 1.S
      }.otherwise {
        // Product in [1, 2): keep the leading one and the next mBits.
        resMan := step2.mul(fmt.mBits * 2 - 1, fmt.mBits)
        roundBit := step2.mul(fmt.mBits - 1)
        stickyBit := step2.mul(fmt.mBits - 2, 0).orR
        expMulAdj := step2.expMul
      }
    }
  }
```

### 处理 subnormal 输出

接下来是比较复杂的一部分：输入的 subnormal 已经规格化成 exp 范围更大的 normal 参与计算，但最终结果仍可能落到 normal 范围以下，这时还要转成 subnormal 或者 zero。这里分两种情况：

1. 第一种情况：exp 小于 eMin（即 1 - bias）。此时结果无法再用 normal 表示，必须转成 subnormal。为此要计算 eMin 与乘积指数之差，也就是尾数需要右移多少位才能把指数降到 eMin；右移后会多舍去一些尾数，因此要更新 round bit 和 sticky bit：新的 round bit 对应新的 1/2，新的 sticky bit 则是在上一轮的基础上，把这次被舍去的位（包括之前的 round bit）一并或（OR）起来。
2. 第二种情况：exp 大于或等于 eMin。此时可以继续用 normal 表示。

这就体现出 round bit 和 sticky bit 的好处了：可以直接在之前算出的 round bit 和 sticky bit 基础上推出新的值。假如把所有情况都考虑进去，把每一步被舍去的尾数都存下来，需要的位数可能很多。比如两个输入数都很小，规格化后的 exp 都只有 `1 - bias - mBits`，那么乘积的 exp 只有 `2 - 2 * bias - 2 * mBits`；要把它恢复到 `1 - bias`，需要右移 `2 * mBits + bias - 1` 位，被舍去的尾数会非常长。与其全部存下来再或（OR），不如在右移的同时就把被舍去的位或（OR）起来。

这就是第三版设计的第四步：

```scala
  val step4 = prefix("step4") {
    new {
      // If the exact product is below the normal range, right-shift the
      // mantissa and derive new RS bits.
      //
      // The shift is eMin - expMulAdj.  Since expAActual >= eMin - mBits,
      // the shift is at most 2*mBits + bias - 1; all mantissa bits may be
      // shifted out.
      // resManAfterShift: mBits; expMulAdjAfterShift: SInt(eBits + 1).
      // Supported results: expMulAdjAfterShift in [-bias, eMax]
      // (fp32: [-127, 127]).
      val resManAfterShift = Wire(UInt(fmt.mBits.W))
      val expMulAdjAfterShift = Wire(SInt((1 + fmt.eBits).W))
      val roundBitAfterShift = Wire(Bool())
      val stickyBitAfterShift = Wire(Bool())

      // True when the exact product is below 2^eMin.  Rounding may still
      // produce the smallest normal.
      val outputSubnormal = step3.expMulAdj < (1 - fmt.bias).S
      when(outputSubnormal) {
        // rightShift: SInt(eBits + 2), range [1, 2*mBits + bias - 1]
        // (fp32: [1, 172]).
        val rightShift = (1 - fmt.bias).S - step3.expMulAdj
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
        stickyBitAfterShift := step3.stickyBit | step3.roundBit | (Seq
          .tabulate(fmt.mBits + 1) { i =>
            Mux(rightShift > (i + 1).S, resManWithLeadingOne(i), false.B)
          })
          .reduce(_ || _)

        // A subnormal result uses unbiased exponent -bias (biased field 0).
        expMulAdjAfterShift := (0 - fmt.bias).S
      }.otherwise {
        // Normal result: keep the product and its RS.
        resManAfterShift := step3.resMan
        roundBitAfterShift := step3.roundBit
        stickyBitAfterShift := step3.stickyBit
        expMulAdjAfterShift := step3.expMulAdj
      }
    }
  }
```

第五步，用新算出的 round bit、sticky bit 和 lsb 来决定如何舍入：

```scala
  val step5 = prefix("step5") {
    new {
      // Decide whether to increment the truncated mantissa.  The increment can
      // carry into the exponent; bits shifted out by the subnormal adjustment
      // are already reflected in the RS bits.
      val increment = Common.roundingLogic(
        io.roundingMode,
        step1.resSign,
        step4.roundBitAfterShift,
        step4.stickyBitAfterShift,
        step4.resManAfterShift(0)
      )
    }
  }
```

第六步和之前一样：尾数加一，然后调整指数。第四步里，subnormal 的 exp 会被设为 `0 - bias`，最后写回时加上 bias 正好是 0，也就是 subnormal 的指数字段；如果尾数加一恰好把它从 subnormal 加成了 normal，那么 exp 加一后正好是 eMin，不需要额外处理：

```
  0.1111111 x 2^eMin
+ 0.0000001 x 2^eMin
--------------------
  1.0000000 x 2^eMin
```

第六步的代码：

```scala
  val step6 = prefix("step6") {
    new {
      // Add the rounding increment; it may carry out of the mantissa
      // (e.g. 11...11 + 1 = 10...00).  Use +& for the extra carry bit.
      // resManAfterPlus: mBits + 1 bits; carryAfterPlus is bit mBits.
      val resManAfterPlus =
        Mux(
          step5.increment,
          step4.resManAfterShift +& 1.U,
          step4.resManAfterShift
        )
      val carryAfterPlus = resManAfterPlus(fmt.mBits)

      // On carry, increment the exponent and clear the mantissa.  This also
      // promotes a rounded subnormal to the smallest normal.
      val expMulAdjAfterPlus =
        Mux(
          carryAfterPlus,
          step4.expMulAdjAfterShift + 1.S,
          step4.expMulAdjAfterShift
        )
      val resManFinal =
        Mux(carryAfterPlus, 0.U, resManAfterPlus(fmt.mBits - 1, 0))

      // Add the bias and pack the result.
      // resExp: SInt(eBits + 1); supported values are [0, 2*bias] for fp32
      // ([0, 254]).  Keep the low eBits bits as the exponent field;
      // out-of-range results (overflow) are ignored.
      val resExp = expMulAdjAfterPlus + fmt.bias.S

      // Compute the final result.
      // Widths: finalSign 1 bit, finalExp eBits, finalMan mBits.
      val finalSign = Wire(Bool())
      val finalExp = Wire(UInt(fmt.eBits.W))
      val finalMan = Wire(UInt(fmt.mBits.W))

      finalSign := step1.resSign
      finalExp := resExp.asUInt(fmt.eBits - 1, 0)
      finalMan := resManFinal
      io.res := fmt.compose(
        finalSign,
        finalExp,
        finalMan
      )

      // Not implemented.
      io.flags := FloatFlags.zero
    }
  }
```

至此，浮点乘法单元的主要逻辑已经完成，支持 normal/subnormal 的输入和输出，以及全部五种 rounding mode。

## 第四版：给第三版增加 zero/infinity/NaN 支持

### 特殊输入

接下来，第四版增加 zero、infinity 和 NaN 支持。之前的代码已经判断过输入的类型，现在只需要再加一些判断，把这几种特殊情况处理掉：

1. 涉及 NaN 的计算，结果都是 qNaN（quiet NaN）。
2. 0 乘以无穷，也是 qNaN。
3. normal/subnormal/无穷乘以无穷，还是无穷。
4. normal/subnormal/零乘以零，还是零。

### 溢出处理

第三版只处理了 subnormal，这里还要处理乘法过程中 exp 超出 eMax 的情况（也就是 biased exponent 超过 `2 * bias`）。做法同样简单：如果舍入之后的 exp 大于 eMax，说明结果已经超过最大可表示的 normal 数 maxFinite（biased exponent 为 `2 * bias`，man 全一）。此时要根据 rounding mode 和结果符号决定最终值：

- round to nearest, ties to even/away：结果都是 infinity。
- round toward positive：结果为正时，最终结果是 infinity；结果为负时，是 -maxFinite。
- round toward negative：结果为正时，最终结果是 maxFinite；结果为负时，是 -infinity。
- round toward zero：正负结果都是 maxFinite。

做好这些处理即可：

```scala
  val step6 = prefix("step6") {
    new {
      // Add the rounding increment; it may carry out of the mantissa
      // (e.g. 11...11 + 1 = 10...00).  Use +& for the extra carry bit.
      // resManAfterPlus: mBits + 1 bits; carryAfterPlus is bit mBits.
      val resManAfterPlus =
        Mux(
          step5.increment,
          step4.resManAfterShift +& 1.U,
          step4.resManAfterShift
        )
      val carryAfterPlus = resManAfterPlus(fmt.mBits)

      // On carry, increment the exponent and clear the mantissa.  This also
      // promotes a rounded subnormal to the smallest normal.
      val expMulAdjAfterPlus =
        Mux(
          carryAfterPlus,
          step4.expMulAdjAfterShift + 1.S,
          step4.expMulAdjAfterShift
        )
      // resManFinal: mBits; overflow uses all ones for maxFinite.
      val resManFinal = Wire(UInt(fmt.mBits.W))

      // resExp: UInt(eBits).  In the normal/subnormal path this is the
      // biased exponent [0, 2*bias] (fp32: [0, 254]); overflow overrides it
      // with the infinity exponent.
      val resExp = Wire(UInt(fmt.eBits.W))

      // Handle exponent overflow.  Select infinity or the largest finite
      // value from the rounding mode and result sign:
      //   RNE: infinity
      //   RNA: infinity
      //   RUP: +infinity, -maxFinite
      //   RDN: +maxFinite, -infinity
      //   RTZ: maxFinite
      // maxFinite has biased exponent 2^eBits-2 and all-ones mantissa.
      when(expMulAdjAfterPlus > fmt.eMax.S) {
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
        resExp := (expMulAdjAfterPlus + fmt.bias.S).asUInt
        resManFinal := Mux(
          carryAfterPlus,
          0.U,
          resManAfterPlus(fmt.mBits - 1, 0)
        )
      }

      // Select the final result from the special-value cases.  NaN has
      // priority, then infinity, then zero; otherwise use the finite path.
      // Every branch below assigns all three fields.
      // Widths: finalSign 1 bit, finalExp eBits, finalMan mBits.
      val finalSign = Wire(Bool())
      val finalExp = Wire(UInt(fmt.eBits.W))
      val finalMan = Wire(UInt(fmt.mBits.W))
      when(step1.isZeroA) {
        // A is zero.
        when(step1.isInfB || step1.isNaNB) {
          // 0 * infinity, or 0 * NaN: qNaN.
          finalSign := false.B
          finalExp := fmt.expQNaN
          finalMan := fmt.manQNaN
        }.otherwise {
          // 0 * finite, or 0 * zero: signed zero.
          finalSign := step1.resSign
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }
      }.elsewhen(step1.isInfA) {
        // A is infinity.
        when(step1.isZeroB || step1.isNaNB) {
          // infinity * 0, or infinity * NaN: qNaN.
          finalSign := false.B
          finalExp := fmt.expQNaN
          finalMan := fmt.manQNaN
        }.otherwise {
          // infinity * finite, or infinity * infinity: signed infinity.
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
          // finite * zero: signed zero.
          finalSign := step1.resSign
          finalExp := fmt.expZero
          finalMan := fmt.manZero
        }.elsewhen(step1.isInfB) {
          // finite * infinity: signed infinity.
          finalSign := step1.resSign
          finalExp := fmt.expInf
          finalMan := fmt.manInf
        }.elsewhen(step1.isNaNB) {
          // finite * NaN: canonical qNaN.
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
    }
  }
```

到这里，浮点乘法单元已经基本完成：支持所有输入/输出类型和全部 rounding mode，只差 exception flag 的计算。当然，有些浮点乘法单元还会做 NaN 的 payload propagation，这里就不做了，统一输出 canonical qNaN。

## 第五版：给第四版增加 exception flag 支持

### underflow 的判定

第五版补上最后一块功能：计算 exception flag。浮点乘法中各类 exception flag 的判定方式如下：

- invalid：运算不合法；在 0 乘以无穷或者出现 sNaN 时设置。
- division by zero：除零，浮点乘法不会出现。
- overflow：结果太大，无法用 normal 表示，也就是舍入后的 exp 超出了 eMax。
- underflow：结果太小，无法用 normal 表示，并且无法精确表示，这个比较复杂：
    - 对于 before rounding，实现起来比较简单：在舍入之前判断 exp，如果 exp 小于 eMin 且结果 inexact，就设置 underflow。
    - 对于 after rounding，实现起来比较复杂：标准要求按 normal 的精度（指数范围无界）来做舍入，再判断结果是否 tiny，所以需要重新做一次舍入，看看舍入之后 exp 是否还小于 eMin 且 inexact。
- inexact：结果无法精确表示，也就是说出现了误差，需要看 round bit、sticky bit，以及是否 overflow。

先来看第一个问题：什么时候 before rounding 和 after rounding 会给出不同的结果？例如，计算结果是 `1.11111111 x 2^(eMin - 1)`，以 round toward positive 为例：对于 before rounding，它的 exp 小于 eMin，且结果 inexact，因此会直接设置 underflow：

```
1.11111111 x 2^(eMin-1)
        ^R

round toward positive: +1
inexact: round == 1
```

R 代表 round bit。

如果是 after rounding，同样以 round toward positive 为例，这个数会舍入到 `1.0 x 2^eMin`，exp 等于 eMin，不会设置 underflow，与 before rounding 的结论不同。

接下来是第二个问题：after rounding 模式下，可以直接拿计算结果的 exp 和 eMin 比较吗？也不行。下面是一个反例 `1.111111101 x 2^(eMin-1)`：

```
1.111111101 x 2^(eMin-1)
        ^R

round to nearest, ties to even: +0
```

标准规定，判断 underflow 时要按 normal 的精度、在指数范围无界的条件下做舍入：此时结果仍然是 `1.1111111 x 2^(eMin-1)`（小于 2^eMin），所以会设置 underflow。但如果直接看最终结果，情况就不一样了：结果属于 subnormal 范围，转成 subnormal 时会舍入到 `1.0 x 2^eMin`：

```
0.1111111101 x 2^eMin
        ^R

round to nearest, ties to even: +1
```

正是这 1 bit 之差，导致 after rounding 模式下计算 underflow 时，需要按 normal 精度重新舍入一次，而不能直接借用最终结果；好在可以直接复用第三步算出来的 round bit 和 sticky bit。

### 计算 exception flags

下面给出相关代码：

首先是 invalid：在 0 乘以无穷或者出现 sNaN 时设置 invalid，其他情况保持前面设置的默认值 false：

```scala
      when(step1.isZeroA) {
        when(step1.isInfB || step1.isNaNB) {
          io.flags.invalid := step1.isInfB || step1.isSNaNB
        }
      }.elsewhen(step1.isInfA) {
        when(step1.isZeroB || step1.isNaNB) {
          io.flags.invalid := step1.isZeroB || step1.isSNaNB
        }
      }.elsewhen(step1.isNaNA) {
        io.flags.invalid := step1.isSNaNA || step1.isSNaNB
      }.otherwise {
        when(step1.isNaNB) {
          io.flags.invalid := step1.isSNaNB
        }
      }
```

division by zero 恒为 false。

overflow 在 exp 大于 eMax 时设置，无论结果是否舍入到了 maxFinite：

```scala
      when(expMulAdjAfterPlus > fmt.eMax.S) {
        io.flags.overflow := true.B
      }
```

接着是 underflow。先看 before rounding 模式下的处理，很简单，只需看 exp 和 eMin 的大小关系：

```scala
      // Set for every exact product below 2^eMin.
      // This is the tininess-before-rounding candidate used in step6.
      val tinyAfterShift = WireDefault(false.B)
      val outputSubnormal = step3.expMulAdj < (1 - fmt.bias).S
      when(outputSubnormal) {
        // The exact product is below 2^eMin; rounding may still promote it
        // to the smallest normal.
        tinyAfterShift := true.B
      }
```

接下来是 after rounding 的处理。如果 exp 小于 eMin - 1，无论怎么舍入都不可能到达 normal 范围，直接设置 tiny；如果 exp 大于 eMin - 1，则一定不 tiny；只有当 exp 恰好等于 eMin - 1 且尾数全一时，才可能因进位跨进 normal 范围。这时要按 normal 精度重新舍入一次（直接用 step3 的结果，也就是按 subnormal 重新对齐之前的值）：

```scala
      // Tininess after rounding.
      //
      // IEEE 754 rounds at the destination precision with an unbounded
      // exponent before testing for tininess.  This is not the same as the
      // coarser subnormal grid used by step4, so decide from step3:
      //
      //   expMulAdj <  eMin - 1: always tiny
      //   expMulAdj >  eMin - 1: never tiny
      //   expMulAdj == eMin - 1: only an all-ones resMan can carry into 2.0
      val tinyAfterRound = Wire(Bool())
      when(step3.expMulAdj < (fmt.eMin - 1).S) {
        // Strictly below half the smallest normal: always tiny.
        tinyAfterRound := true.B
      }.elsewhen(step3.expMulAdj > (fmt.eMin - 1).S) {
        // At or above the smallest normal: never tiny.
        tinyAfterRound := false.B
      }.otherwise {
        // expMulAdj == eMin - 1: only an all-ones significand can carry.
        when(step3.resMan === ((1 << fmt.mBits) - 1).U) {
          // Recompute the increment from step3 RS at normal precision.
          // This is the rounding that can cross into the smallest normal.
          val incrementForTiny = Common.roundingLogic(
            io.roundingMode,
            step1.resSign,
            step3.roundBit,
            step3.stickyBit,
            step3.resMan(0)
          )

          // Increment => carry to 2.0, i.e. the smallest normal, so not
          // tiny.  No increment => the unbounded result is still below the
          // smallest normal, so tiny.
          tinyAfterRound := !incrementForTiny
        }.otherwise {
          // No carry is possible, so the unbounded result remains below the
          // smallest normal.
          tinyAfterRound := true.B
        }
      }
```

然后是 inexact：

```scala
          // Inexact when any bit was discarded, or on overflow.
          io.flags.inexact := step4.roundBitAfterShift || step4.stickyBitAfterShift || io.flags.overflow
```

最后，把两种判定方式结合起来，就得到了 underflow：

```scala
          // IEEE 754 raises underflow only for a tiny result that is also
          // inexact; an exact subnormal has no underflow.
          when(io.tininessMode === TininessMode.Before) {
            io.flags.underflow := step4.tinyAfterShift && io.flags.inexact
          }.otherwise {
            io.flags.underflow := tinyAfterRound && io.flags.inexact
          }
```

这样，就得到了第五版的浮点乘法单元：功能已经全部实现，只是面积和时序上还没做任何优化。

在 [ASAP7](https://github.com/The-OpenROAD-Project/asap7) 的 TT 工艺角、2 GHz 目标频率下，评估了第五版浮点乘法单元做 FP32 乘法时的面积和延迟（纯组合逻辑，不考虑 pipeline）：

- 面积：432 um^2
- 延迟：1.16 ns

那么，这个延迟主要来自哪里？关键路径是：

1. 统计 subnormal 输入的 leading zero，并左移。
2. (mBits+1) x (mBits+1) 位的乘法器。
3. 重新规格化，把乘法结果向右移动。
4. 计算舍入，得到最终结果。

开源实现 [fudian](https://github.com/OpenXiangShan/fudian/blob/pipeline/src/main/scala/fudian/FMUL.scala) 里有几个优化思路值得借鉴：

1. 统计 subnormal 输入的 leading zero，但并不左移，直接把两个尾数送进 (mBits+1) x (mBits+1) 的乘法器。
2. 没有直接用 Chisel 的 `*`，而是自己实现了 Booth + CSA 乘法器。
3. 由于第一步没有对齐尾数，乘积需要在后面重新对齐；但此时可以直接用第一步的 leading zero 统计结果推算左移位数，不需要重新对乘法结果求 leading zero 个数。
4. 这里还用到了一个 trick：各种浮点格式下，subnormal 乘以 subnormal 的结果都远小于最小的 subnormal，最终只能是零或者最小的 subnormal，因此这种情况可以单独处理。这样一来，剩下的情况至少有一个输入是 normal，可以简化很多。

这样，就把 leading zero 统计从关键路径上去掉了，从串行变成了并行。

## 第六版：把 leading zero 计数从第五版的关键路径拿走

接下来做这个优化：乘法之前不把 subnormal 规格化，只记录 leading zero count；算出乘积后，再对乘积左移。这样，leading zero count 的逻辑就不在关键路径上，可以和乘法并行。

先看第一步的改动：去掉规格化步骤，只保留 leading zero count。根据上面的讨论，subnormal x subnormal 的结果太小，实际只需要考虑 normal x subnormal，因此只做一次 leading zero count，哪个是 subnormal 就数哪个：

```scala
  val step1 = prefix("step1") {
    new {
      // Split the operands into sign, exponent, and mantissa.
      val (signA, expA, manA) = fmt.decompose(io.a)
      val (signB, expB, manB) = fmt.decompose(io.b)

      // Classify the operands; special values are selected in step 6.
      val (isZeroA, isSubnormalA, isInfA, isNaNA, isQNaNA, isSNaNA) =
        fmt.classify(expA, manA)
      val (isZeroB, isSubnormalB, isInfB, isNaNB, isQNaNB, isSNaNB) =
        fmt.classify(expB, manB)

      // Convert the exponent field to an unbiased exponent.  Subnormals use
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

      // Select the subnormal mantissa whose leading zeros determine the
      // exponent correction.  If both operands are subnormal, the result is
      // already known to be zero or the smallest subnormal, so one operand is
      // sufficient for the main datapath.  manSubnormal is mBits wide.
      val manSubnormal = Mux(isSubnormalA, manA, manB)
      // manLeftShift is the number of left shifts needed to move the highest
      // set bit of manSubnormal to bit mBits.  The same value is subtracted
      // from the product exponent after the product is shifted left.
      val manLeftShift = WireInit(0.U(log2Ceil(fmt.mBits + 1).W))
      for (i <- 0 until fmt.mBits) {
        when(manSubnormal(i) === 1.U) {
          // The last matching assignment wins, so the highest set bit
          // determines the shift: bit i moves to bit mBits after shifting by
          // mBits - i.
          manLeftShift := (fmt.mBits - i).U
        }
      }

      // Keep the subnormal mantissa unnormalized; for normal inputs, restore
      // the hidden leading one.  manAActual is mBits + 1 bits wide.
      val manAActual =
        Mux(isSubnormalA, manA, manA + (1 << fmt.mBits).U)
      val manBActual =
        Mux(isSubnormalB, manB, manB + (1 << fmt.mBits).U)

      // Result sign.
      val resSign = signA ^ signB
    }
  }
```

接着看第二步：此时乘积还没有规格化，指数只需要 eBits + 1 位：

```scala
  val step2 = prefix("step2") {
    new {
      // Multiply the mantissas (including the hidden one).  mul is 2 * mBits +
      // 2 bits wide and lies in [2^mBits, 2^(2*mBits + 2)).
      val mul = step1.manAActual * step1.manBActual
      // Unbiased product exponent.  Both unbiased exponents are eBits wide;
      // use +& to preserve the extra carry bit.
      val expMul = Wire(SInt((fmt.eBits + 1).W))
      expMul := step1.expAUnbiased +& step1.expBUnbiased
    }
  }
```

第三步，结合前两步的结果：当输入至少有一个是 subnormal 时，把乘积左移并调整 exp，这样乘积又回到了上面讨论的两种 Case：

```scala
  val step3 = prefix("step3") {
    new {
      // Normal x normal: the product is in [1, 4) x 2^(expA + expB).
      // Normal x subnormal: the unnormalized subnormal significand scales the
      // product down by 2^manLeftShift, so the product is shifted left by
      // manLeftShift and the exponent is corrected by the same amount.
      val mulLeftShifted = Wire(UInt((fmt.mBits * 2 + 2).W))
      // A normal x subnormal product can be as small as
      // 2^(2*eMin - mBits), so keep one extra exponent bit.
      val expMulAfterLeftShift = Wire(SInt((fmt.eBits + 2).W))
      when(step1.isSubnormalA || step1.isSubnormalB) {
        mulLeftShifted := step2.mul << step1.manLeftShift
        // manLeftShift is unsigned; zero-extend it before converting to
        // SInt so the shift amount is treated as a positive value.
        expMulAfterLeftShift := step2.expMul -% step1.manLeftShift
          .pad(fmt.eBits + 2)
          .asSInt
      }.otherwise {
        mulLeftShifted := step2.mul
        expMulAfterLeftShift := step2.expMul
      }

      // Next, normalize the product from [1, 4) to [1, 2).  If the product
      // is in [2, 4), carry is set: shift right by one and increment the
      // exponent.  If it is in [1, 2), the exponent is unchanged.
      // Example with mBits = 2: 1.1b * 1.1b = 10.01b.
      // mul = 0b110 * 0b110 = 0b100100, carry = mul[5] = 1,
      // expMulAdj = expMul + 1.

      val carry = mulLeftShifted(fmt.mBits * 2 + 1)
      // resMan: mBits, without the implicit leading one.
      val resMan = Wire(UInt(fmt.mBits.W))
      // expMulAdj: SInt(eBits + 2).  Normal x normal products use
      // [2*eMin, 2*eMax + 1]; normal x subnormal products extend the low end
      // to 2*eMin - mBits.
      val expMulAdj = Wire(SInt((fmt.eBits + 2).W))

      // RS: roundBit is the first discarded bit (1/2 LSB); stickyBit is the
      // OR of all remaining discarded bits.  This is sufficient for all five
      // rounding modes.
      // carry == 1: resMan = mul[2*mBits : mBits+1] (mBits bits),
      //             round = mul[mBits], sticky = mul[mBits-1 : 0].orR.
      // carry == 0: resMan = mul[2*mBits-1 : mBits] (mBits bits),
      //             round = mul[mBits-1], sticky = mul[mBits-2 : 0].orR.
      val roundBit = Wire(Bool())
      val stickyBit = Wire(Bool())

      when(carry) {
        // Product in [2, 4): drop the leading one and keep the next mBits.
        resMan := mulLeftShifted(fmt.mBits * 2, fmt.mBits + 1)
        roundBit := mulLeftShifted(fmt.mBits)
        stickyBit := mulLeftShifted(fmt.mBits - 1, 0).orR
        expMulAdj := expMulAfterLeftShift + 1.S
      }.otherwise {
        // Product in [1, 2): keep the leading one and the next mBits.
        resMan := mulLeftShifted(fmt.mBits * 2 - 1, fmt.mBits)
        roundBit := mulLeftShifted(fmt.mBits - 1)
        stickyBit := mulLeftShifted(fmt.mBits - 2, 0).orR
        expMulAdj := expMulAfterLeftShift
      }
    }
  }
```

第四步到第六步和第五版相同，这里不再重复。

经过这样的优化，重新评估面积和延迟：

- 面积：第六版 435 um^2，第五版 432 um^2
- 延迟：第六版 1.02 ns，第五版 1.16 ns

比第五版快了 0.14 ns。

## 第七版：把指数范围判断逻辑提前到 Mux 之前

为了优化时序，把第四步里「指数是否落在 subnormal 范围」（`outputSubnormal`）的判断和右移位数（`rightShift`）提前到第三步：先对两种情况分别做范围比较，再用 Mux 选出结果，这样就把比较挪到了 Mux 前面，缩短了关键路径：

```scala
  val step3 = prefix("step3") {
    new {
      // Normal x normal: the product is in [1, 4) x 2^(expA + expB).
      // Normal x subnormal: the unnormalized subnormal significand scales the
      // product down by 2^manLeftShift, so the product is shifted left by
      // manLeftShift and the exponent is corrected by the same amount.
      val mulLeftShifted = Wire(UInt((fmt.mBits * 2 + 2).W))
      // A normal x subnormal product can be as small as
      // 2^(2*eMin - mBits), so keep one extra exponent bit.
      val expMulAfterLeftShift = Wire(SInt((fmt.eBits + 2).W))
      when(step1.isSubnormalA || step1.isSubnormalB) {
        mulLeftShifted := step2.mul << step1.manLeftShift
        // manLeftShift is unsigned; zero-extend it before converting to
        // SInt so the shift amount is treated as a positive value.
        expMulAfterLeftShift := step2.expMul -% step1.manLeftShift
          .pad(fmt.eBits + 2)
          .asSInt
      }.otherwise {
        mulLeftShifted := step2.mul
        expMulAfterLeftShift := step2.expMul
      }

      // Next, normalize the product from [1, 4) to [1, 2).  If the product
      // is in [2, 4), carry is set: shift right by one and increment the
      // exponent.  If it is in [1, 2), the exponent is unchanged.
      // Example with mBits = 2: 1.1b * 1.1b = 10.01b.
      // mul = 0b110 * 0b110 = 0b100100, carry = mul[5] = 1,
      // expMulAdj = expMul + 1.

      val carry = mulLeftShifted(fmt.mBits * 2 + 1)
      // resMan: mBits, without the implicit leading one.
      val resMan = Wire(UInt(fmt.mBits.W))
      // expMulAdj: SInt(eBits + 2).  Normal x normal products use
      // [2*eMin, 2*eMax + 1]; normal x subnormal products extend the low end
      // to 2*eMin - mBits.
      val expMulAdj = Wire(SInt((fmt.eBits + 2).W))

      // RS: roundBit is the first discarded bit (1/2 LSB); stickyBit is the
      // OR of all remaining discarded bits.  This is sufficient for all five
      // rounding modes.
      // carry == 1: resMan = mul[2*mBits : mBits+1] (mBits bits),
      //             round = mul[mBits], sticky = mul[mBits-1 : 0].orR.
      // carry == 0: resMan = mul[2*mBits-1 : mBits] (mBits bits),
      //             round = mul[mBits-1], sticky = mul[mBits-2 : 0].orR.
      val roundBit = Wire(Bool())
      val stickyBit = Wire(Bool())

      // Compute the subnormal decision and shift amount here, in parallel
      // with the product normalization.  The subnormal result is provisional
      // because rounding may still promote it to the smallest normal.
      val outputSubnormal = Wire(Bool())
      // Number of right shifts for a subnormal result: eMin - expMulAdj.
      // Range: [1, mBits + bias - 1] (fp32: [1, 149]).
      val rightShift = Wire(UInt(fmt.eBits.W))

      when(carry) {
        // Product in [2, 4): drop the leading one and keep the next mBits.
        resMan := mulLeftShifted(fmt.mBits * 2, fmt.mBits + 1)
        roundBit := mulLeftShifted(fmt.mBits)
        stickyBit := mulLeftShifted(fmt.mBits - 1, 0).orR
        expMulAdj := expMulAfterLeftShift + 1.S
        // expMulAdj = expMulAfterLeftShift + 1, so
        // expMulAdj < eMin  <=>  expMulAfterLeftShift < -bias.
        outputSubnormal := expMulAfterLeftShift < (-fmt.bias).S
        // rightShift = eMin - expMulAdj
        //            = (1 - bias) - (expMulAfterLeftShift + 1)
        //            = -bias - expMulAfterLeftShift.
        rightShift := (-fmt.bias.S - expMulAfterLeftShift).asUInt
      }.otherwise {
        // Product in [1, 2): keep the leading one and the next mBits.
        resMan := mulLeftShifted(fmt.mBits * 2 - 1, fmt.mBits)
        roundBit := mulLeftShifted(fmt.mBits - 1)
        stickyBit := mulLeftShifted(fmt.mBits - 2, 0).orR
        expMulAdj := expMulAfterLeftShift
        // expMulAdj = expMulAfterLeftShift, so
        // expMulAdj < eMin  <=>  expMulAfterLeftShift < 1 - bias.
        outputSubnormal := expMulAfterLeftShift < (1 - fmt.bias).S
        // rightShift = eMin - expMulAdj
        //            = (1 - bias) - expMulAfterLeftShift.
        rightShift := ((1 - fmt.bias).S - expMulAfterLeftShift).asUInt
      }
    }
  }
```

这样，第四步直接用第三步算出来的 `outputSubnormal` 和 `rightShift` 做后续计算：

```scala
  val step4 = prefix("step4") {
    new {
      // If the exact product is below the normal range, right-shift the
      // mantissa and derive new RS bits.
      //
      // The shift is eMin - expMulAdj.  Since expAUnbiased >= eMin,
      // the shift is at most mBits + bias - 1; all mantissa bits may be
      // shifted out.
      // resManAfterShift: mBits; expMulAdjAfterShift: SInt(eBits + 1).
      // Supported results: expMulAdjAfterShift in [-bias, eMax]
      // (fp32: [-127, 127]).
      val resManAfterShift = Wire(UInt(fmt.mBits.W))
      val expMulAdjAfterShift = Wire(SInt((1 + fmt.eBits).W))
      val roundBitAfterShift = Wire(Bool())
      val stickyBitAfterShift = Wire(Bool())

      // Set for every exact product below 2^eMin.
      // This is the tininess-before-rounding candidate used in step6.
      val tinyAfterShift = WireDefault(false.B)

      // Handle a provisional subnormal result from step3.  Rounding may
      // still promote it to the smallest normal.
      when(step3.outputSubnormal) {
        // Include the implicit leading one; it can become round or sticky.
        // resManWithLeadingOne: mBits + 1 bits.
        val resManWithLeadingOne = step3.resMan + (1 << fmt.mBits).U
        resManAfterShift := resManWithLeadingOne >> step3.rightShift

        // The exact product is below 2^eMin; rounding may still promote it
        // to the smallest normal.
        tinyAfterShift := true.B

        // round = mantissa bit (rightShift - 1).
        roundBitAfterShift := false.B
        for (i <- 0 until (fmt.mBits + 1)) {
          when(step3.rightShift === (i + 1).U) {
            roundBitAfterShift := resManWithLeadingOne(i)
          }
        }

        // sticky = old round/sticky | all mantissa bits below round
        // (index < rightShift - 1).
        stickyBitAfterShift := step3.stickyBit | step3.roundBit | (Seq
          .tabulate(fmt.mBits + 1) { i =>
            Mux(step3.rightShift > (i + 1).U, resManWithLeadingOne(i), false.B)
          })
          .reduce(_ || _)

        // A subnormal result uses unbiased exponent -bias (biased field 0).
        expMulAdjAfterShift := (0 - fmt.bias).S
      }.otherwise {
        // Normal result: keep the product and its RS.
        resManAfterShift := step3.resMan
        roundBitAfterShift := step3.roundBit
        stickyBitAfterShift := step3.stickyBit
        expMulAdjAfterShift := step3.expMulAdj
      }
    }
  }
```

经过这样的优化，重新评估面积和延迟：

- 面积：第七版 439 um^2，第六版 435 um^2，第五版 432 um^2
- 延迟：第七版 0.98 ns，第六版 1.02 ns，第五版 1.16 ns

比第六版又快了 0.04 ns。

## 第八版：减少指数的 bias 计算

前七个版本里，指数都被还原成不带 bias 的实际值：开头先减去一个 bias，最后输出时再加回来。这样一来一回会多花一些延迟。第八版让中间的指数也带 bias：输出时就不用再加 bias，只需在求两个指数之和时减去一个 bias，再把中间各种指数的比较和计算按带 bias 的约定调整一下即可。

第一步计算带 bias 的指数，这里要特判 subnormal：为了优化时序，既然 subnormal 的 exp 字段是 0，而实际 biased exponent 是 1，可以直接把 Mux 换成一个加法；同时因为 zero 最后会单独判断，这里只需要看 exp 字段是否为 0，不必再根据 man 区分 subnormal 和 zero：

```scala
      // Biased exponent of the operand: its exponent field, except that a
      // subnormal uses eMin = 1 - bias, whose biased value is 1.
      // expABiased/expBBiased: UInt(eBits); range [0, 2 * bias] (0 only for a
      // zero operand, whose datapath result is never used).
      val isSubnormalOrZeroA = expA === 0.U
      val isSubnormalOrZeroB = expB === 0.U
      val expABiased = expA + isSubnormalOrZeroA
      val expBBiased = expB + isSubnormalOrZeroB
```

一个类似的优化是：normal 的 mantissa 需要补上隐含的前导 1，那干脆把「不是 subnormal/zero」这个信号放到最高位：

```scala
      val manAActual = Cat(!isSubnormalOrZeroA, manA)
      val manBActual = Cat(!isSubnormalOrZeroB, manB)
```

这样就省去了加法和 Mux。

接下来第二步计算指数之和时，先把两个带 bias 的指数相加，再减去 bias：

```scala
      // Biased product exponent.  Both biased exponents are eBits wide;
      // use +& to preserve the extra carry bit. Subtract bias to drop the extra bias added.
      // So expMul is bias larger than the actual exponent.
      // range: [2 - bias, 3 * bias]
      val expMul = Wire(SInt((fmt.eBits + 2).W))
      expMul := (step1.expABiased +& step1.expBBiased)
        .pad(fmt.eBits + 2)
        .asSInt - fmt.bias.S
```

剩下的代码基本就是按指数带 bias 的约定做一些调整，这里不再赘述；最后输出时，也就不需要再加 bias 了。

经过这样的优化，重新评估面积和延迟：

- 面积：第八版 439 um^2，第七版 439 um^2，第六版 435 um^2，第五版 432 um^2
- 延迟：第八版 0.94 ns，第七版 0.98 ns，第六版 1.02 ns，第五版 1.16 ns

比第七版又快了 0.04 ns。

## 第九版：去掉左移，仅进行一次右移

### 为什么可以只右移一次

第八版为了统一处理 normal x normal 和 normal x subnormal，做了这样的处理：subnormal 的 mantissa 开头有 leading zero，normal x subnormal 的乘积开头也会有 leading zero；为此先统计 subnormal 的 leading zero count，再把乘积左移，将乘积开头的 1 对齐到 normal x normal 时的位置，这样后续只需判断最高位有没有进位。但如果乘积结果落在 subnormal 范围，后面还要再右移一次。于是左移和右移都在关键路径上。能不能去掉左移、只保留一次右移呢？

答案是可以的。之前的左移只是为了统一两种情况、方便判断进位；其实只要知道 subnormal 的 leading zero count，就可以直接找到进位所在的位置，也能算出对应的乘积指数，从而判断结果是 normal 还是 subnormal。这样，算出最终结果只需要一次右移，就能同时处理有无进位、结果是 normal 还是 subnormal 等各种情况。

下面来看几个例子，首先回顾一下 normal x normal 乘积的两种情况，用 `^` 标出的是结果尾数的最低位：

```
  1.aaaaaaa x 2^expA
x 1.bbbbbbb x 2^expB
= ?

Case 1:
 1.cccccccccccccc x 2^(expA+expB)
         ^1234567 

Case 2:
1c.cccccccccccccc x 2^(expA+expB)
normalize to ->
1.ccccccccccccccc x 2^(expA+expB+1)
        ^12345678
```

对于 normal x normal，进位总是看固定的 `2 * mBits + 1` 位，再根据进位判断尾数截取到哪一段、指数是否要加一。对于 normal x subnormal，进位的位置要根据 subnormal 的 leading zero count 决定。假设 leading zero count 等于 1（只数 mantissa 部分的零，隐含的 0 不算）：

```
  1.aaaaaaa x 2^expA
x 0.0bbbbbb x 2^expB
= ?

Case 3:
0.01cccccccccccc x 2^(expA+expB)
normalize to ->
1.cccccccccccc x 2^(expA+expB-2)
        ^12345

Case 4:
0.1ccccccccccccc x 2^(expA+expB)
normalize to ->
1.ccccccccccccc x 2^(expA+expB-1)
        ^123456
```

当 leading zero count 等于 1 时，进位在 `2 * mBits - 1` 这一位上；推广一下，进位就在 `2 * mBits - leadingZeroCount` 位上，其中 `leadingZeroCount` 是 subnormal 的 mantissa 开头零的个数。由于从第八版开始，中间状态保存的都是带 bias 的 exponent，记 expABiased=expA+bias、expBBiased=expB+bias，那么乘积的指数就是 expABiased+expBBiased-bias。记这个值为 expMul（它同时也等于 expA+expB+bias），下面按这个约定来做指数计算。

再看指数的变化：如果忽略进位，normal x subnormal 情况下规格化后的指数是 expMul-leadingZeroCount-1，normal x normal 情况下则是 expMul。即使考虑进位，最多也只会差 1。但为了时序，先不管进位，只判断这个指数落在 normal 还是 subnormal 的指数范围。无论落在哪一边，都能很快算出右移位数，使右移之后最终结果中不带隐含前导 1 的 mantissa 落在 [mBits-1:0] 这段位上：

1. normal x normal 时，设 expMulAfterShift 等于 expMul；normal x subnormal 时，设 expMulAfterShift 等于 expMul-leadingZeroCount-1。也就是说，expMulAfterShift 是暂不考虑进位、将结果规格化后对应的指数。
2. 如果 expMulAfterShift >= 1，说明结果落在 normal 的指数范围（此时它是 biased exponent），右移位数就是 mBits（normal x normal）或 mBits-leadingZeroCount-1（normal x subnormal），示意如下：

```
Case 1 (normal x normal):
 1.cccccccccccccc x 2^(expA+expB)
right shift by mBits=7:
 1.ccccccc
  
Case 2 (normal x subnormal):
0.01cccccccccccc x 2^(expA+expB)
right shift by mBits-leadingZeroCount-1=5:
  1.ccccccc
```

3. 如果 expMulAfterShift <= 0，就落到了 subnormal 的指数范围。此时右移是为了把指数变回 subnormal 对应的 1-bias（即 eMin）：结果 mantissa 的 LSB 要对应 2^(eMin-mBits)，而原乘积的 LSB 对应 2^(expA+expB-2*mBits)，所以两种情况下的右移位数都是 mBits+1-expMul：

```
1.cccccccccccccc x 2^(expA+expB)
               ^
LSB (^) is 2^(expA+expB-2*mBits), to make LSB equals to 2^(eMin-mBits).
Right shift by (eMin-mBits)-(expA+expB-2*mBits) = 1 - bias + mBits - expA - expB = 1 + mBits - expMul
```

可见，无论是 normal x normal 还是 normal x subnormal，都只需要一次右移就能留下最终需要的 mantissa，不再需要左移。

接下来要处理进位。前面一边根据 leading zero count 直接去乘积里找进位，另一边又先忽略进位、直接算右移位数，但最终还是要处理进位。其实不复杂：进位时 mantissa 要整体右移一位，右边也就多舍去一位；而右移时这些位并没有真正丢掉，都还在移出来的结果里。所以只需多加一个 Mux，在进位时把 mantissa 的截取位置挪高一位，再相应处理 round/sticky 位和指数即可。

这里还有一个遗留问题：划分 normal/subnormal 范围时没有考虑进位，所以范围可能划错。唯一可能出错的情况，是指数刚好等于 eMin-1，进位后又变成了 normal，这种情况需要特殊处理。

再来讲一个处理 round/sticky 位的 trick。之前的代码都是根据右移位数逐位判断 round 和 sticky。对于 round bit，有一种更省事的做法：给要右移的数在低位补一位 0，整体右移后，最低位自然就是 round bit。对于 sticky，之前的做法是对原数逐位判断是否会被舍去，再做 orR 规约；更快的做法是，根据右移位数把原数左移，让所有被舍去的位都堆到高位，再对这部分做 orR 规约，时序会比逐位判断好一些。

和之前一样，也要针对进位与不进位两种情况分别计算 round/sticky；还要为 tininess after rounding 的计算准备一份 round/sticky。这里不再赘述，具体推导见下面的代码注释。

### 代码实现

接下来看代码。首先是计算 leading zero count 的部分：为了统一 normal x normal 和 normal x subnormal 两种情况，这里直接计算 leading zero count+1，并在 normal x normal 时将其设为 0，以简化后续逻辑：

```scala
      // manLeftShift is the number of left shifts needed to move the highest
      // set bit of manSubnormal to bit mBits.  The same value is taken out of
      // the product exponent in step3 and out of the right shift in step4, so
      // no left shift is ever built.
      // The scan has to be gated: manSubnormal still holds manB when neither
      // operand is subnormal, while step3 uses manLeftShift unconditionally.
      // range: [0, mBits]
      val manLeftShift = WireInit(0.U(log2Ceil(fmt.mBits + 1).W))
      when(isSubnormalA || isSubnormalB) {
        for (i <- 0 until fmt.mBits) {
          when(manSubnormal(i) === 1.U) {
            // The last matching assignment wins, so the highest set bit
            // determines the shift: bit i moves to bit mBits after shifting by
            // mBits - i.
            manLeftShift := (fmt.mBits - i).U
          }
        }
      }
```

这样，计算 expMulAfterShift 就很简单：

```scala
      // Biased exponent of the product as if the subnormal significand had been
      // normalized.  A normal x subnormal product can be as small as
      // 2^(2*eMin - mBits), so keep one extra exponent bit.  The subnormal
      // boundary eMin - 1 is biased 0.
      // range: [2 - bias - mBits, 3*bias]
      val expMulAfterShift = Wire(SInt((fmt.eBits + 2).W))
      expMulAfterShift := step2.expMul - step1.manLeftShift
        .pad(fmt.eBits + 2)
        .asSInt
```

接下来，按照上面推导出来的公式，计算右移的位数：

```scala
      // The right shift R follows from where the result LSB has to land: the
      // product occupies bits [2*mBits - 1, 0] of mul >> R, so its LSB has
      // weight 2^(expMul - 2*mBits + R).
      //   Normal result: the LSB has weight 2^(expMulAdj - mBits), and
      //     expMulAdj is expMul - manLeftShift plus the carry, so
      //     R = mBits + carry - manLeftShift.
      //   Subnormal result: the LSB weight is fixed at 2^(eMin - mBits), so
      //     R = mBits + 1 - bias - expMul.
      // Both candidates come from the exponents and manLeftShift alone, so the
      // shifter starts as soon as the product is ready.  Only the normal result
      // depends on the carry, and only by one bit, so the carry is left out
      // here and step4 takes the mantissa one bit higher when it is set.
      // Normal shift candidate, without the carry.
      // range: [0, mBits]
      val normalRightShift = fmt.mBits.U - step1.manLeftShift
      // Subnormal shift candidate.  step2.expMul is already biased, so
      // mBits + 1 - bias - expMul with an unbiased expMul is mBits + 1 - expMul
      // here.  The subtraction wraps when the product is normal, and the value
      // is unused then.
      // range: [1, mBits + bias - 1]
      val subnormalRightShift = Wire(SInt((fmt.eBits + 2).W))
      subnormalRightShift := (fmt.mBits + 1).S((fmt.eBits + 2).W) - step2.expMul
      // Set while the normalized product's biased exponent, without the carry,
      // is at or below 0 (unbiased eMin - 1), i.e. while the product is below
      // the smallest normal.  Such a result has its exponent pinned to eMin, so
      // its LSB weight is fixed at 2^(eMin - mBits); the subnormal shift
      // candidate is the larger one exactly then, and this single comparison
      // picks the shift.
      // It deliberately ignores the carry, since the shifter must not wait for
      // it.  A product exactly on the boundary therefore counts as subnormal
      // here; the bit that the carry adds is already part of this shift amount,
      // and step4 decides the actual result with the carry in hand.
      val outputSubnormal = Wire(Bool())
      outputSubnormal := expMulAfterShift <= 0.S
      // range: [0, mBits + bias - 1] (fp32: [0, 149])
      val rightShift = Wire(UInt((fmt.eBits + 2).W))
      rightShift := Mux(
        outputSubnormal,
        subnormalRightShift.asUInt,
        normalRightShift.pad(fmt.eBits + 2)
      )
```

接下来进行右移。这里用到了前面提到的 round bit trick：先在低位补零，整体右移后再取出 round bit。由于还要支持 tininess after rounding 的计算，需要多补一位用于算 tiny：

```scala
      // The single right shift.  Two zero bits hang below the product so that
      // the shift also puts the bits just below the mantissa window on fixed
      // positions; window, round, and sticky then need no comparison per
      // product bit.  With shifted(j) = mul(j + rightShift - 2), a normal
      // shift gives the layout
      //   shifted(mBits + 2)      implicit leading one of a normal result
      //   shifted(mBits + 1 : 2)  result mantissa, mBits bits
      //   shifted(1)              round bit (1/2 LSB)
      //   shifted(0)              one bit finer than the round bit, i.e. the
      //                           round bit of the unbounded-precision rounding
      //                           that tininess after rounding has to use
      // and everything below the round bit is the sticky part.  Taking the
      // mantissa one bit higher when the carry is set moves all of it up by one
      // bit.
      val shifted = Cat(step2.mul, 0.U(2.W)) >> step3.rightShift
```

之前提到，计算进位时可以直接根据 subnormal 的 leading zero count 找到对应位置：

```scala
      // carry: set when the product is in [2, 4) rather than [1, 2).  That is
      // one product bit.  With both operands normal the product spans
      // [2^(2*mBits), 2^(2*mBits + 2)), so it is bit 2*mBits + 1.  With a
      // subnormal operand whose significand has its MSB at 2^i, the product's
      // MSB is at 2^(mBits + i) or one bit above it, so the carry is bit
      // mBits + 1 + i.
      // Either way it is a single product bit, selected without a shifter, so
      // it is ready as soon as the product is, in parallel with the shift
      // above.  The priority scan over manSubnormal is repeated here rather
      // than sharing step1.manLeftShift, so that neither scan waits for the
      // other.
      val carry = Wire(Bool())
      carry := step2.mul(fmt.mBits * 2 + 1)
      when(step1.isSubnormalA || step1.isSubnormalB) {
        carry := false.B
        for (i <- 0 until fmt.mBits) {
          when(step1.manSubnormal(i) === 1.U) {
            carry := step2.mul(fmt.mBits + 1 + i)
          }
        }
      }
```

这里没有复用上面算出来的 manLeftShift，而是直接复制了一份 leading zero count 逻辑。有了这些信息，就可以根据是否进位决定从哪里取 mantissa、怎么算 round bit 和 sticky bit，这里用到了上面说的 trick：

```scala
      // Set when the carry moves the mantissa one bit up.  The boundary shift
      // already includes that bit, so only a normal shift sees it here; a
      // subnormal result does not use it.
      val shiftOne = !step3.outputSubnormal && carry

      // resManAfterShift: mBits, without the implicit leading one, which sits
      // on bit mBits + 2 of the shifted word, or on bit mBits + 3 when the
      // carry moved the mantissa up.
      val resManAfterShift =
        Mux(
          shiftOne,
          shifted(fmt.mBits + 2, 3),
          shifted(fmt.mBits + 1, 2)
        )

      // RS: roundBit is the first discarded bit (1/2 LSB); sticky is the OR of
      // all remaining discarded bits.  This is sufficient for all five
      // rounding modes.
      val roundBitNoShiftOne = shifted(1)
      // One bit further up when the shift is one bit more.
      val roundBitAfterShift =
        Mux(shiftOne, shifted(2), roundBitNoShiftOne)

      // sticky = all product bits below round (index < rightShift - 1).
      // Shifting the product up by what the right shift discarded moves
      // exactly those bits to the top of the word, so their OR needs no
      // comparison per bit.  rightShift can be larger than the product is
      // wide, so the amount is clamped to 0: every product bit is below the
      // round bit then, and ORing the whole product is the right answer.
      val stickyShift = Wire(UInt(log2Ceil(2 * fmt.mBits + 3).W))
      stickyShift := Mux(
        step3.rightShift > (fmt.mBits * 2 + 3).U,
        0.U,
        (fmt.mBits * 2 + 3).U - step3.rightShift
      )
      // The product with the discarded low bits lifted to the top of the word.
      // The amount reaches 2*mBits + 3, one past the top product bit, so the
      // shift needs one extra bit and the slice drops what leaves the product.
      val mulLeftShifted = Wire(UInt((fmt.mBits * 2 + 2).W))
      mulLeftShifted := (step2.mul << stickyShift)(fmt.mBits * 2 + 1, 0)
      val stickyNoShiftOne = mulLeftShifted.orR
      // With the shift one bit more, the round bit joins the sticky.
      val stickyBitAfterShift =
        Mux(
          shiftOne,
          stickyNoShiftOne | roundBitNoShiftOne,
          stickyNoShiftOne
        )
```

其余还有一些与 tininess 相关的处理，这里就不列出代码了。

以 fp32 为例，第九版比第八版又快了 0.14 ns。

## 性能评估

以下是各版本在不同浮点格式下的面积和延迟：

|                   | V5   | V6   | V7   | V8   | V9   |
|-------------------|------|------|------|------|------|
| bf16 Latency (ns) | 0.81 | 0.75 | 0.71 | 0.67 | 0.60 |
| bf16 Area (um^2)  | 125  | 118  | 119  | 122  | 124  |
| fp16 Latency (ns) | 0.88 | 0.81 | 0.78 | 0.73 | 0.65 |
| fp16 Area (um^2)  | 144  | 145  | 147  | 150  | 150  |
| tf32 Latency (ns) | 0.95 | 0.82 | 0.81 | 0.77 | 0.66 |
| tf32 Area (um^2)  | 148  | 162  | 156  | 150  | 158  |
| fp32 Latency (ns) | 1.16 | 1.02 | 0.98 | 0.94 | 0.80 |
| fp32 Area (um^2)  | 432  | 435  | 439  | 439  | 441  |

能看出来，在功能一致的前提下，V5 到 V9 的延迟稳步下降，有时也会付出一定的面积代价。不同格式下，各版本面积和延迟的变化也不太一样，还有优化空间。当然，这只是当前设定（工艺库、频率）下的结论；换个工艺库，结论可能完全不同。这里主要展示的是优化延迟的思路。

## 小结

到这里，这篇《动手写一个 FPU（1）》就结束了。经过九个版本的迭代，最终写出了一个符合 IEEE 754 标准的浮点乘法单元。浮点乘法单元算是 FPU 里比较简单的部件，但各种 corner case 和时序优化还是有不少坑。希望这篇博客能帮你弄明白计算机里的浮点运算到底是怎么实现的。

各版本的代码见 [fpu-from-scratch](https://github.com/jiegec/fpu-from-scratch/tree/master/fpu/src/fpu)。

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了上述文档。
