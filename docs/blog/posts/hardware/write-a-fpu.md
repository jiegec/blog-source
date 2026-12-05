---
layout: post
date: 2026-12-04
tags: [fp,fpu,ieee754]
draft: true
categories:
    - hardware
---

# 动手写一个 FPU（1）

## 前言

最近研究了各种浮点计算硬件（[链接 1](https://jia.je/kb/hardware/nvidia_tensor_core.html)，[链接 2](https://jia.je/kb/hardware/fp_rounding.html)，[链接 3](https://jia.je/kb/hardware/gpgpu.html)），但发现自己对 FPU 到底做了哪些事情、以及硬件具体是怎么实现和优化的，并不是那么明白。所以自己动手写一个 FPU，从无到有，再进行优化。

<!-- more -->

这个系列的第一篇博客的目标是：实现一个符合 IEEE-754 标准的浮点乘法单元。

## IEEE-754

首先快速回顾一下 IEEE-754 是如何规定浮点格式和运算的，这里只讨论二进制浮点，不涉及十进制浮点。浮点数分为三个部分：sign，exponent 和 mantissa（官方称呼是 significand，这里统一用 mantissa，缩写为 man，避免缩写和 sign 冲突）。常见的几种浮点格式，每部分的位数见下（Sign-Exp-Man）：

- FP64: 1-11-51
- FP32: 1-8-23
- TF32: 1-8-10
- FP16: 1-5-10
- BF16: 1-8-7

Exponent 采用移码，Bias 等于 `2^(eBits-1) - 1`，比如 FP32 的 Bias 就是 `2^7 - 1 = 127`。

浮点数分为如下五类：

- Zero：Exp 和 Man 都是零，有正零和负零
- Normal：Exp 在 `[1, 2^eBits - 2]`，考虑 Bias，对应 `[2 - 2^(eBits - 1), 2^(eBits - 1) - 1]`，比如 FP32 的 Exp 范围就是 `[-126, 127]`，Man 有隐含的一：`1.Man * 2^Exp`
- Subnormal：Exp 置为零，但实际表示的 Exp 是 `2 - 2^(eBits - 1)`，即 Normal 范围里的最小 Exp，比如 FP32 就是 -126，Man 没有隐含的一：`0.Man * 2^Exp`
- Infinity：Exp 置为全一即 `2^eBits - 1`，且 Man 全零，有正无穷和负无穷
- NaN：Exp 置为全一即 `2^eBits - 1`，且 Man 非零，分 quiet NaN 和 signaling NaN

计算的时候，先按无限精度来计算，然后再 round 到一个可以表示的浮点数上。有这些 rounding mode：

- roundTiesToEven：round 到最近的浮点数，如果到两个浮点数距离相同，就选 mantissa 是偶数的那一个
- roundTiesToAway；round 到最近的浮点数，如果到两个浮点数距离相同，就选 mantissa 更大的那一个
- roundTowardPositive：向正无穷方向 round
- roundTowardNegative：向负无穷方向 round
- roundTowardZero：向零 round

对于二进制浮点，roundTiesToAway 可以不实现，其他四个都要实现。

运算的时候，还会生成五种 exception flag：

- invalid：运算不合法
- division by zero：除零
- overflow：结果太大，无法用 normal 表示
- underflow：结果太小，无法用 normal 表示，并且结果无法精确表示
- inexact：结果无法精确表示，也就是出现了误差

其中，underflow 信号因为历史原因，有两种不同的实现方法：

- 一种是在 rounding 之前（ARM/PowerPC/SPARC）：以 rounding 之前的结果的范围，决定是否出现 underflow
- 一种是在 rounding 之后（x86/RISC-V/MIPS/LoongArch）：以 normal 的范围考虑 rounding，是否出现 underflow

二者在一些边界情况下会出现不一样的结果。

到这，背景知识就介绍的差不多了，接下来，就开始动手写 FPU 里的浮点乘法单元。

## 浮点乘法

### 原理

首先，分析一下浮点乘法需要做什么：先考虑最简单的情况，两个 normal 浮点数相乘，以 bf16 为例，应该是：

```
  1.aaaaaaa x 2^expA
x 1.bbbbbbb x 2^expB
-------------------------------
 cc.cccccccccccccc x 2^(expA+B)
```

可见，就是尾数（带有开头的 1.）相乘，然后指数相加。但是最终的这个结果肯定是不能直接拿来存的，它有两个问题：

首先，小数点前可能是一位（比如 1.0 x 1.1 = 1.1），也可能是两位（比如 1.1 x 1.1 = 10.01），如果是后者，那么重新规格化的时候，还得整体右移一位，同时指数加一。

其次，尾数太长，无法保存下来，必须要舍入；舍入的时候，要根据第一步的结果，找到最低位应该在哪一位：

```
Case 1:
 c.cccccccccccccc x 2^(expA+B)
         ^1234567 

Case 2:
cc.cccccccccccccc x 2^(expA+B)
normalize to ->
c.ccccccccccccccc x 2^(expA+B+1)
        ^12345678
```

用 `^` 标出来的就是结果尾数里的最低位，可见两种情况，被舍掉的位数不同：第一种情况，整数部分没有出现进位，舍去的就是最低 7 位；第二种情况，整数部分出现了进位，舍去的就是最低 8 位。

为啥舍去的是哪些尾数这么重要呢？回忆 rounding mode，看看实现这些 rounding mode 需要做哪些判断：

- round toward zero：最简单的模式，尾数总是不变的，不需要看舍去的部分是多少
- round toward positive/negative：这两种比较简单，只需要看被舍去的部分是零还是非零。比如说，对于 round toward positive，如果被舍去的部分是零，说明结果是精确的，那就不变；如果被舍去的部分非零，说明结果介于两个浮点数之间，那就根据它的符号位来决定，尾数是否要加一
- round to nearest, ties to even/away：这两种情况比较复杂，需要判断三种情况，分别是：
    - 比 0.5 要小：以 Case 1 被舍去的 7 位 ccccccc 为例，就是要小于 0b1000000，此时尾数不变
    - 比 0.5 要大：以 Case 1 被舍去的 7 位 ccccccc 为例，就是要大于 0b1000000，此时尾数加一
    - 刚好等于 0.5：以 Case 1 被舍去的 7 位 ccccccc 为例，就是要恰好等于 0b1000000，舍入到 even（要让 `^` 指向的那一位变成 0）或者 away（尾数加一）

所以，核心就是首先看被舍去的部分的最高位，判断它是不是小于 0.5，再看其余的位是不是全零，从而判断它是不是恰好等于 0.5。此时两个 Case 被舍去的部分不同，要判断的位也就不同。

### 第一版

接下来，就用 Chisel 语言开始编写第一版的浮点乘法单元。这一版特别简单，只支持 normal 范围的输入，并假设结果依然还在 normal 范围里，只实现 round toward zero 模式，不计算 flags。此时要做的事情就是：

1. 解析输入的信号，把它的 sign、exp 和 man 信号解出来
2. 把 bias 加回到 exp，恢复 man 开头的 1，然后对两个尾数求乘法，同时计算 exp 之和
3. 根据乘法进位与否，判断是 Case 1 还是 Case 2，结果的尾数是乘积的哪一段
4. 把结果转回 sign、exp 和 man 格式

首先来看第一部分，解析输入并恢复 exp 和 man：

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

为了支持多种浮点格式，代码里用到的各种宽度，都是根据浮点格式动态算出来的：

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

有了这个定义以后，可以很容易地支持各种浮点格式，比如：

```scala
object FloatFmt {
  val fp32 = FloatFmt("fp32", 32, 8, 23)
  val tf32 = FloatFmt("tf32", 32, 8, 10)
  val fp16 = FloatFmt("fp16", 16, 5, 10)
  val bf16 = FloatFmt("bf16", 16, 8, 7)
}
```

回到浮点乘法实现。第二步，就要做尾数的乘法，和指数的加法：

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

接下来，就需要判断两种不同的 Case 了，根据乘积的 `2 * mBits + 1` 位判断，然后把最高位 1 和往后的 mBits 位提取出来，指数也做相应的调整；由于是 round toward zero (RTZ)，不需要考虑被舍去的部分是多少。

```scala
  val step3 = prefix("step3") {
    new {
      // Normalize the product into [1, 2).
      //
      // If the product is in [2, 4), the carry bit is set: shift right by one
      // (dropping the low bit is exact for RTZ) and increment the exponent.
      //
      // Example with mBits = 2: 1.1b * 1.1b = 10.01b.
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
      // Example with mBits = 2: 1.1b * 1.0b = 1.1b.
      // mul = 0b11000, so resMan = mulAdj[3:2] = 0b10.
      val resMan = mulAdj(fmt.mBits * 2 - 1, fmt.mBits)
    }
  }
```

最后一步，就是把 exp 的 bias 加回去，再组装起来：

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

这样，就成功计算出了第一版浮点乘法器。

## 参考

最后给出一些文档，可供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)
