# 钟表字盘返印编码册

小型传统机器学习后端。分组折外平滑目标编码、未知类别回退，全部均值与编码在 **ε=0.5 差分隐私**下基于加噪后的返印件数计算。提供台账校验与导入、参数校验与同步计算、结果复核（批号额度：每批最多两册）、印刷班脱敏查阅和 CSV 导出。完整业务口径见 [BUSINESS.md](BUSINESS.md)。

## 本地运行

```sh
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19340/api/health
curl -fsS http://127.0.0.1:19340/api/spec
```

API 默认监听 `127.0.0.1:19340`。接口文档在 `/api/docs`，机器可读规范在 `/api/openapi.json`。数据保存在 SQLite 具名卷中，`docker compose down` 后仍可使用。服务首次启动会装载模拟业务数据，并自动为旧库补建批号口径列与额度表。

| 本地演示账号 | 口令 | 权限 |
|---|---|---|
| `analyst@demo.local` | `Demo-2611!` | 导入数据、运行计算、核对结果 |
| `admin@demo.local` | `Demo-2611!` | 分析员权限及结果复核（批准占用批号额度） |
| `viewer@demo.local` | `Demo-2611!` | 仅查阅已批准的加噪结果并导出脱敏 CSV，看不到原始返印标签与精确返印件数 |

## 差分隐私与额度口径

- 每个统计分区（历史折外各折、冻结全量历史）发布两个加噪计数（总件数、返印件数），各耗 ε/2，每册合计 ε=0.5；噪声为双侧几何分布，输出非负且返印不超过件数。
- `dp_noise_seed` 固定噪声流：同批号口径（批号、件号、类别固定，标签可整体替换）重传且种子相同时，加噪结果逐字节复现。
- 复核通过才占用额度，同一批号口径最多两册；并发扣不齐整册退回，重试不重复扣，换批重算需重新复核。
- 印刷班读者看不到来源表 `reprint` 列、逐件标签列和精确返印件数列，只能看到加噪件数、编码与 Brier 分数。

## 本地检查（无需第三方依赖）

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
  python3.11 test-artifacts/yangyang-dial-reprint/tests/domain_checks.py -v
PYTHONDONTWRITEBYTECODE=1 \
  python3.11 test-artifacts/yangyang-dial-reprint/tests/quota_logic_checks.py -v
```

`service_checks.py` 覆盖 SQLAlchemy 额度事务与 viewer 脱敏，需先安装 `backend/requirements.txt`。

## API 工作流

1. `POST /api/auth/login` 接收带 `email`、`password` 的 JSON。后续业务请求通过 `Authorization: Bearer <access_token>` 鉴权。
2. `GET /api/spec` 查看 CSV 列、参数（含 `dp_noise_seed`）和结果口径。`GET /api/datasets` 查找演示台账，或用 `POST /api/datasets` 提交带 `name`、`csv` 的 JSON。
3. `POST /api/runs` 提交 `dataset_id`、`label` 和可选的 `settings`。响应包含运行 ID 及最终状态。`GET /api/runs/{id}` 返回业务指标、加噪表格或失败原因。
4. 负责人调用 `POST /api/runs/{id}/review`，提交 `decision`（`approved` 或 `rejected`）和 `note`；批准响应带批号额度占用情况。批准后可通过 `GET /api/runs/{id}/export/{table_key}` 下载业务表（viewer 自动脱敏）。表名和字段从运行结果取得。

## 代码与配置

- `backend/src/domain` 实现数据规范、模拟样本和业务算法。
- `backend/src/services` 与 `backend/src/models` 实现台账、计算、用户权限和复核记录。
- `backend/src/routes`、`schemas` 和 `controllers` 提供 FastAPI 接口与输入输出约束。
- `backend/migrations` 和 `backend/scripts` 提供 SQLite 初始化和可重复执行的演示数据装载。

可在 `.env` 中配置 `BACKEND_PORT`、`SEED_DEMO` 和 `JWT_SECRET`。演示账号、默认签名密钥及模拟台账用于本地验证。启用演示数据也可执行 `docker compose exec -T backend python -m scripts.seed_demo`。
