# 投资组合模拟追踪

每周把选股结果上传到 `picks/`。看板**打开时才更新**：如果数据没到最近一个收盘的交易日，网页会自动让 GitHub 重新下载行情并计算（约 2–3 分钟），新数据出来后自动换上。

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

## 更新

- 打开看板时自动判断：数据没到最近一个收盘日（收盘后 20 分钟起算，含节假日和半天交易日）就自动更新。
- 右上角 **⟳ 更新**：任何时候强制重算一次。
- 需要先点 **🔑** 粘贴一次 GitHub 访问密钥（每个浏览器 / 设备一次，只存在本浏览器里）：
  GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token；
  Repository access 只选 `invest-tracker`；Permissions → Repository permissions → **Actions: Read and write**；其他都不选。
- 没有密钥的设备只能看到上一次更新的数据。
- 也可以在仓库 **Actions → 更新看板 → Run workflow** 手动运行。
- 盘中运行不会把当天未收盘的价格算进去（只用已经收盘的交易日）。

## 本地测试

```bash
pip install -r requirements.txt
python tracker/build.py --mock      # 用模拟行情，不需要联网
open site/index.html
```
