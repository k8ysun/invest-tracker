# 投资组合模拟追踪

每周把选股结果上传到 `picks/`，每天美股收盘后自动更新看板。

看板地址：https://k8ysun.github.io/invest-tracker/

## 规则

| 项目 | 规则 |
|---|---|
| 信号日 | 文件名或文件夹名里的日期；没有就读表头 `close_YYYY_MM_DD` |
| 买入 | 信号日之后的第一个交易日（NYSE），**开盘价** |
| 卖出 | 买入日 + 26 周；当天是交易日就当天卖，否则顺延到下一个交易日，**开盘价** |
| 价格 | 复权价（含分红、拆股） |
| 权重 | 按 `weight` 列；没有这一列就等权。中途不调仓 |
| 基准 | SPY（标普500）、QQQ（纳斯达克100）、DIA（道琼斯），同样的买卖日 |
| 拿不到数据的股票 | 剔除，按剩余权重重新分配，看板上会提示 |
| 中途退市/停牌 | 按最后可得价格计 |

每个组合单独计算，不合并。

## 每周怎么加组合

1. 打开仓库的 `picks` 文件夹 → 右上角 **Add file → Upload files**
2. 把 CSV 拖进去 → 点 **Commit changes**

几分钟后看板会自动更新（新组合会显示"待买入"，买入日开盘后开始计算）。

**文件名不能重复**，否则会覆盖旧文件。建议在文件名前面加上日期，比如
`2026-11-23_picks_15.csv`。文件名（去掉 .csv）就是看板上显示的组合名。

CSV 只需要有 `ticker` 列，其余列（name、model_rank、model_score 等）会显示在个股明细里。

## 手动更新

仓库 → **Actions → 更新看板 → Run workflow**。

## 本地测试

```bash
pip install -r requirements.txt
python tracker/build.py --mock      # 用模拟行情，不需要联网
open site/index.html
```
