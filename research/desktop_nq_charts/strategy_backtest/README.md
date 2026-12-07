# MNQ ICT 策略

MNQ(微型纳斯达克期货)1分钟日内策略的程序化与回测项目,基于用户自己的
ICT 价格行为交易经验(扫荡 + MSS + FVG 模型)。策略规则见 [docs/STRATEGY.md](docs/STRATEGY.md)。

## 目录结构
```
data/
  raw/          原始历史数据(未处理)
  processed/    清洗/转换后的数据(统一时区、格式)
src/            策略与回测核心代码
notebooks/      探索性分析 / 可视化
backtests/      回测结果输出(报告、权益曲线等)
docs/           策略规则文档
```

## 开发状态
- [x] 项目框架搭建
- [x] 策略规则初步整理(docs/STRATEGY.md)
- [x] 历史数据接入(Databento MNQ 1分钟, 2023-01~2025-12, 已交叉验证)
- [ ] 结构检测:摆动高低点 / 等高等低
- [ ] 扫荡(sweep)检测
- [ ] MSS(结构反转)检测
- [ ] FVG 检测
- [ ] 信号合成 + 回测引擎
- [ ] 震荡过滤器(规避第四种情况)
- [ ] 参数优化 / 走查(walk-forward)验证
- [ ] 实盘/模拟盘对接
