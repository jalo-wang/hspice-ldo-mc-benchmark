# 把 sizing 主链路移植到 HSPICE —— 方案（未动手）

日期：2026-08-07　状态：**只出方案，等定优先级**

## 一、现状：主链路为什么没被移植

现有 120 个 HSPICE deck 的输入是 `circuits/*/tb_asap7_mc.sp`。而这个文件是
`benchmark/gen_mc_tb.py` 从 `tb_asap7.sp` 生成的，生成时按 `DROP` 正则砍掉了
`x2 / x3 / Ib2 / Ib3 / CL2 / CL3 / Iload2 / Iload3 / VVDDApsrr / VVDDdc`
（见 `gen_mc_tb.py:29`）。

也就是说 HSPICE deck 里只有 `x1` 一路环路测试，**PSRR 支路（x2）和 DC 扫描支路
（x3）从源头就不在**。

而优化器真正驱动的是 `tb_asap7.sp`：`circuits/*/config_asap7.json` 的
`circuit_file` 指向它，`NgspiceBenchmark` 逐个设计点改它的 `.param` 再跑 ngspice。

## 二、缺口清单

| tb_asap7.sp 里的指标 | 依赖 | HSPICE 现状 |
| --- | --- | --- |
| `dcgain1` / `dcgain2` | x1 | ✅ 已有 |
| `gain_bandwidth_product1/2` | x1 | ⚠ 已有，但叫 `ugf1/ugf2` |
| `phase_margin1/2` | x1 | ⚠ 已有，但叫 `pm1/pm2` |
| `vout_max` | x3 | ✅ 已有（但来源是 x1 不是 x3） |
| `DCPSRp1` / `DCPSRp2` | **x2** | ❌ 缺 |
| `LNR1` / `LNR2`（线性调整率） | **x3** | ❌ 缺 |
| `LR`（负载调整率） | **x3** | ❌ 缺 |
| `Vdrop` 扫描（0.3~0.9V） | **x3** | ❌ 缺 |
| `Power1` / `Power2` | **x3** | ❌ 缺 |
| `vos1` / `vos2` | **x3** | ❌ 缺 |

`config_asap7.json` 的四条正则里，有两条（`gain_bandwidth_product1`、
`phase_margin1`）在 HSPICE deck 里根本匹配不到。所以现有 config **不可能**直接
指向 HSPICE。

## 三、三块工作

### 3.1 生成器扩展：从 `tb_asap7.sp` 起，保留三路 testbench

现在 `generate_hspice.py` 的 `pre_control_testbench()` 是「取 `.control` 之前的
全部内容」。改成读 `tb_asap7.sp` 后这一步不变，**难点在 `.control` 里那一长串
`alter` + 分析序列怎么落到 HSPICE**。

ngspice 在一个 deck 里连做了 5 组不同的扫描（两次 `dc VVDDdc` 不同负载、一次
`dc Iload3`、两次 `ac` 不同负载）。HSPICE 一个 deck 只能有一个 `.dc`。两条路：

| 方案 | 做法 | 取舍 |
| --- | --- | --- |
| **A. 分 deck（建议）** | 每个「分析类型 × 负载」出一个独立 deck，负载靠 `.param PARAM_ILOAD` 固定 | 和现有 max/min 分 deck 模式一致；天然可并行；`.lis` 里每个 measure 名唯一，解析无歧义。代价：deck 数从 24/电路 涨到约 60/电路 |
| B. `.alter` 块 | 一个 deck 里叠多个 `.alter`，每块重跑全部分析 | deck 数不变，但 `.lis` 里同名 measure 会出现多次，现有 `parse_measures` 取 `matches[-1]` 会拿到最后一个 alter 的值 —— 必须改成按 alter 段切分，或给每段起不同名 |

**建议走 A**，理由是解析歧义是这类移植最容易埋雷的地方，而服务器上 deck 变多只是
多占并行槽，不是问题。

### 3.2 `.measure` 翻译：工作量比看上去小

ngspice 的 `meas dc` 和 HSPICE 的 `.measure dc` 语法基本一一对应，`let` 算出来的
派生量正好是 HSPICE `PARAM=` 的**正确**用法（引用已测得的 measure 结果）：

```text
ngspice:  meas dc ppavl1 PP V(vout6) from=0.63 to=0.77
HSPICE:   .measure dc ppavl1 PP V(vout6) FROM=0.63 TO=0.77

ngspice:  let LNR1 = ppavl1/avgval1/0.14
HSPICE:   .measure dc LNR1 param='ppavl1/avgval1/0.14'

ngspice:  let Power1 = -1*Ivdd1*0.7
HSPICE:   .measure dc Power1 param='-1*Ivdd1*0.7'
```

注意 `0.7` 是硬编码的标称电源，跨 corner 时应改成 `'VDD_NOM'`，否则 vlo/vhi
两档的功耗算错——**这是 ngspice 原版就有的问题，移植时顺手修掉**。

### 3.3 `HspiceBenchmark` + 新 config

照 `NgspiceBenchmark` 写一个平行类，差别只在：

- `_prepare_circuit`：把 `.param` 注入进 HSPICE deck（逻辑可直接复用）
- 执行：`hspice -i <deck> -o <prefix>`，从 `.lis` 而不是 stdout 取指标
- 一个设计点要跑多个 deck → 需要在类里聚合，且沿用 `run_hspice.run_deck` 的
  `failed` 判据（退出码 / 超时 / 许可证 / `**error**` 四合一）
- 新建 `config_asap7_hspice.json`，**不要改 ngspice 那份**，否则基线没法对比

指标名建议在新 config 里保持和 ngspice 同名（`gain_bandwidth_product1` 等），
生成器侧改输出名去迁就，这样两边 JSON 可以逐字段对齐。

## 四、工作量与风险

| 项 | 量级 | 说明 |
| --- | --- | --- |
| 3.1 生成器扩展 | 中 | 主要是把 5 组扫描拆成 deck 矩阵，逻辑不复杂但要逐条核对 |
| 3.2 measure 翻译 | 小 | 语法几乎一一对应 |
| 3.3 HspiceBenchmark | 小 | 有现成类可照抄 |
| **4.x 与 ngspice 逐指标交叉验证** | **大** | 5 电路 × 约 14 指标 × TT nominal，**必须等许可证** |

主要风险：

1. **一个设计点的墙钟时间会涨。** 现在 ngspice 一个设计点跑一个 deck；A 方案下要
   跑 5~6 个。优化器几十上百次评估，这个乘数要先用一个真实 deck 量出来再估，
   不要拍脑袋。
2. **`pm` 不是相位裕度。** 主链路里它叫 `phase_margin1`，名字比 `pm1` 更容易被
   当成真的相位裕度。移植时保持同名便于对比，但要在 config 和文档里写死这一点。
3. **`vout_max` 换了来源。** 现在 HSPICE 的 `vout_max` 来自 x1，而 ngspice 主链路
   的 `vout_max` 来自 x3 的 `dc Iload3` 扫描在 100mA 处的取值。两者数值应该接近但
   不是同一个东西，交叉验证时不要把这条的偏差当成仿真器差异。

## 五、验收判据建议

TT nominal 下，5 个电路的全部指标，HSPICE 与 ngspice 的相对偏差进入一张**事先写死**
的容差表。不进的逐条给归因（模型差异 / 测量口径 / 收敛），**而不是回头放宽容差**。
容差表在拿到第一批真实数据之前就要定稿。
