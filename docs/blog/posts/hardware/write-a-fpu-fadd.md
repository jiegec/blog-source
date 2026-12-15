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

实现完[浮点乘法](./write-a-fpu-fmul.md)，接下来就是同样非常常见的浮点加法单元。

<!-- more -->

于是这个系列第二篇的目标是：实现一个符合 IEEE 754 标准的浮点加法单元。

## 浮点加法原理

先分析一下浮点加法要做什么。虽然说是浮点加法，但因为浮点有符号位，而且浮点并不能用补码的那套方法简单地把加法和减法统一起来，所以浮点加法器实际上就是同时支持了浮点加法和浮点减法。

从最简单的情况开始：两个浮点数相加，以 bf16 为例，假如都是正数，并且指数相同（expA=expB）：

```
  a.aaaaaaa x 2^expA
+ b.bbbbbbb x 2^expB
-------------------------------
 cc.ccccccc x 2^expA
```

求和里，可能会进位也可能不进，那就根据进位与否来决定尾数是否要右移，同时调整指数。如果 expA 和 expB 不相等，不妨设 expA > expB，那么 A 必然是 normal（如果 A 是 subnormal，不存在更小的 exp），此时就要右移 B 的尾数，让它和 A 的指数一致：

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

此时依然有进位和不进位两种可能，指数还是由 A 来主导。

但如果是减法，那情况可能就不一样了，假如还是 expA=expB，且 A 的绝对值比 B 更大：

```
  a.aaaaaaa x 2^expA
- b.bbbbbbb x 2^expB
-------------------------------
  c.ccccccc x 2^expA
```

此时不但不会进位，反而可能出现很多前导零：`1.1111111 - 1.1111110 = 0.0000001`，此时需要重新 normalize，可能需要大量的右移，甚至减法求出零。

总而言之，浮点加法的主要流程是：

1. 找到指数更大的那个浮点数，让另一个浮点数的尾数右移，使得二者指数相等
2. 把对齐后的尾数进行加法或减法
3. 重新规格化，计算出结果

## 参考

最后给出一些文档，供实现时参考：

- [Handbook of Floating-Point Arithmetic](https://link.springer.com/book/10.1007/978-3-319-76526-6)
- [fudian](https://github.com/OpenXiangShan/fudian)
- [IEEE 754-2019](https://ieeexplore.ieee.org/document/8766229)

这里用到的一些实现和优化，参考了 Handbook of Floating-Point Arithmetic 和 fudian 的实现。

