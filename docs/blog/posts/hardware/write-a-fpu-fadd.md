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

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。

