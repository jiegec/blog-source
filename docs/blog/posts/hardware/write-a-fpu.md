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

## 参考

最后给出一些文档，可供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)
