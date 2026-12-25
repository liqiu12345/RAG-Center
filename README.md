```markdown
# RAG Center

> 工程练习：检索中台能力拆解与效果闭环（面试/技术验证，非生产平台）。

FastAPI + pgvector + Elasticsearch；Embedding/LLM 走 OpenAI 兼容 API。重点是 **召回 → 融合 → 精排 → 租户约束 → 评测** 可对照、可回退。

## 核心能力

- 租户隔离知识库；Celery 异步切块 / Embedding / 双写索引
- 检索：`vector` / `bm25` / `hybrid`（RRF）；可选 Qwen3 精排、query 改写
- plan × profile（speed / balanced / quality）；调试台 + RAGAS 离线评测

## 技术栈

FastAPI · Celery/Redis · PostgreSQL+pgvector · Elasticsearch · React/Vite

## 快速开始

```bash
docker compose up -d
cp .env.example .env          # 填 MODEL_API_KEY / LLM_API_KEY 等
pip install -e .
alembic upgrade head

# 终端1
uvicorn app.main:app --reload --port 8000
# 终端2
celery -A app.celery_app worker --loglevel=info

# 可选前端
cd frontend && cp .env.example .env && npm i && npm run dev
```

- API 文档：http://127.0.0.1:8000/docs  
- 鉴权：`Authorization: Bearer rk_live_...`（本地可 `AUTH_ENABLED=false`）  
- 换 Embedding 维度后需重建索引

## 常用接口（`/api/v1`）

| 动作 | 方法 |
|------|------|
| 建库 | `POST /knowledge-bases/create` |
| 上传文档 | `POST /documents/upload`（异步，需 Worker） |
| 查文档状态 | `GET /documents/{id}`（1成功 / 2失败 / 3处理中） |
| 检索 | `POST /rag/retrieve`（`profile` 或 `kb_ids` 多库） |

```bash
curl -X POST http://127.0.0.1:8000/api/v1/rag/retrieve \
  -H "Authorization: Bearer rk_live_你的key" \
  -H "Content-Type: application/json" \
  -d '{"kb_id":"<kb_id>","user_id":"demo","query":"退款时限？","profile":"balanced"}'
```

更多示例见 `curltest/`；租户说明见 `docs/`；完整变量见 `.env.example`。

## 离线评测（可选）

```bash
pip install -e ".[eval]"
python scripts/run_retrieval_eval.py \
  --dataset eval/datasets/ecommerce_retrieval.json \
  --api-key rk_live_你的key --profile balanced \
  --output eval/reports/balanced.json
```
```
