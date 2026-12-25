# RAG Center 万字深度解析（架构答辩口述稿）

> 事实源：`rag-center` 仓库代码、README、eval 报告、tests；CodingFlow 侧仅引用 `flow/adapters/rag.py` 与 `docs/FULL_MODULES_GUIDE.md` 的联调边界。  
> 写作口吻：架构答辩口述体。诚实区分「教学可跑 / 工程可演示」与「生产多租户完备」。  
> 重要边界：HarnessPRD / Offer Agent 内嵌的轻量 RAG（SQLite / 本地哈希向量 / Milvus Lite 可降级）**不是**本仓这套完整检索中台——面试时必须划清，禁止混谈。

---

## 一、开场与定位：检索中台，不是聊天机器人

各位面试官好。今天我汇报的模块叫 **RAG Center（rag-center）**。它对外暴露的是一组可鉴权的检索与索引 API，对内是一套「文档 → 切块 → Embedding → 双路索引 → 多模式召回 → 可选精排 / 证据编排 / Research」的工程链路。我想先把产品定位说死，免得后面被问成「你是不是又做了一个 ChatGPT 套壳」。

RAG Center **不是**聊天机器人。它不负责陪用户闲聊，也不把「一次生成长文」当作主交付物。它的主交付物是：**可租户隔离的证据供给能力**——给定 query 与知识库范围，返回可追溯到 `chunk_id` / `document_id` / `kb_id` 的片段，并附带检索模式、融合、降级、租户策略等 metadata。生成可以发生在上游业务（例如 CodingFlow 的 Agent / MCP 检索工具），也可以发生在本仓的 Research Finalizer；但中台本体的职责始终是 **检索可治理**，不是「话术好看」。

第二句定位：**它是能力中台，不是业务 App 里的附属检索函数。** 知识库 CRUD、文档异步索引、向量库与倒排库双写、套餐档位、离线评测、索引版本切换，这些都在本仓闭环。CodingFlow 只通过薄适配器上传本轮产物并轮询索引状态；深度能力留在 rag-center。

第三句定位，也是面试里最容易翻车的一句：  
**请不要把 HarnessPRD / Offer Agent 里的「教学版轻量 RAG」和本仓混为一谈。**

| 维度 | HarnessPRD / Offer 内嵌轻量 RAG | 本仓 RAG Center |
|------|----------------------------------|-----------------|
| 形态 | 业务进程内附属能力 | 独立 FastAPI 服务 + Celery Worker |
| 向量 | 本地哈希 / Milvus Lite 等，可降级跳过 | PostgreSQL + pgvector（完整模式） |
| 关键词 | 可能仅本地倒排或可无 | Elasticsearch 8 + IK 分词 |
| 融合 | 轻量双路或单路 | vector / bm25 / hybrid(RRF)，多库全局融合 |
| 精排 | 通常无或可选 | Qwen3-Rerank（可开关，失败可降级） |
| 租户 | 教学用户隔离为主 | API Key → tenant_id，plan / profile / 配额 |
| 评测 | 黄金集 Hit@K 等偏演示 | Hit@K / nDCG / RAGAS context_* + 实验对比报告 |
| 失败语义 | 常「检索失败则空上下文继续生成」 | 单路可降级；双路全挂则 `RETRIEVAL_FAILED`；完整模式不静默 skip 依赖 |

我会反复强调这张表。因为答辩时一旦把「本地哈希 256 维可降级」说成「我们线上也是这样」，或者反过来把「pgvector + ES + Celery」说成「Offer Agent 里已经有了」，评委立刻知道你没分清系统边界。

一句话收束开场：  
**RAG Center 解决的是「生成不能只靠摘要硬编，要有可治理的证据供给」；并且把索引一致性、维度契约、降级语义、套餐策略与评测回归，当成工程问题而不是 Prompt 技巧。**

---

## 二、业务背景：为何需要独立 RAG 中心

软件团队引入大模型之后，常见痛点不是「模型不会写字」，而是 **证据链断裂**。客服要答退款时效、HR 要答差旅标准、CodingFlow 要基于本轮 PRD/接口文档做后续检索——这些场景里，模型如果只看摘要、只看对话窗口，就会编造数字、编造条款、编造接口字段。返工成本表现为「幻觉」，根因是 **没有稳定、可更新、可评测的知识供给面**。

如果把检索焊死在某个业务仓库里，会出现四类现实问题：

1. **复用成本高**：客服、研发助手、流水线 Agent 各写一套切块与 Embedding，维度和切块策略发散，无法共享同一份知识库。  
2. **证据不可治理**：召回结果没有统一的 `chunk_id`、索引版本、降级标记，无法做引用追溯与线上反馈回流。  
3. **评测做不起来**：改了 Prompt 体感变好，却不知道 Hit@K / context_precision 有没有掉；没有独立服务，很难对「检索本身」做 A/B。  
4. **多知识库与多租户搅在一起**：A 公司政策库和 B 公司政策库、甚至同一租户的电商库与差旅库，必须隔离；业务侧临时拼 SQL 很容易串库。

因此我们把 RAG 抽成中心：**上游只关心「上传什么、检索什么」；中心关心「怎么切、怎么嵌、怎么索引、怎么融合、怎么限流、怎么评测」。** 业务背景压成三句话：

- 降低各业务重复造检索轮子的成本；  
- 把「证据」做成可版本、可追溯、可配额的资产；  
- 用离线指标约束「体感变好但指标变差」的幻觉式优化。

流量形态也要说清楚：这不是秒杀式交易系统。典型是 **中低 QPS、中等延迟敏感、索引写入异步、检索读路径要稳**。真正紧的约束是 Embedding / Rerank / LLM 的费用与超时、双存储一致性、以及「依赖半残时是否诚实暴露」。合规上，本仓有租户 API Key、plan 差异化、请求级限流，但并不等于已经具备公网 SaaS 级合规审计与物理隔离——这一点后文会当局限讲，不包装。

---

## 三、原有方案对照：四类常见做法为何不够

我们对照过四类「看起来能用」的方案。

**方案 A：纯向量检索。**  
优点是语义近邻好，口语化 query（「退款要几天」）能打到「七个工作日内」这类表述。缺点是专有名词、编号、金额、条款号往往弱；中文短 query 更容易漂到「主题相关但不可当证据」的段落。评测里也能看到：Speed（纯 vector）在 Recall 上通常输给 Hybrid。

**方案 B：纯关键词 / BM25。**  
倒排索引对字面命中极强，适合政策条文、接口字段名、错误码。缺点是同义改写与口语 paraphrasing 弱；用户说「背调要问啥」，库里写「背景调查询问清单」，字面可能打不中。

**方案 C：每次临时拼 Prompt，不做独立索引。**  
把整份文档塞进上下文，或每次现场切块。短文档能演示，长知识库立刻爆上下文、爆费用，且无法多业务复用，更无法做 Hit@K 回归。

**方案 D：单库无版本、同步双写。**  
上传接口里同步 Embedding + 写 ES，HTTP 超时与失败语义纠缠；切块策略变更后无法灰度；旧向量与新向量混在同一集合，维度一变全库报错。

RAG Center 的选择是：**独立服务 + 异步索引 + 双路召回 RRF 融合 + 索引版本 + 套餐化检索档位 + 评测闭环。** 这不是「技术炫技」，而是对上述四类失败模式的直接回应。

---

## 四、硬约束：五条不能退让的工程前提

定位带来几条很硬的约束，直接决定架构不能「随便套一个 LangChain 教程」。

### 4.1 Embedding 维度契约

`Chunk.embedding` 列类型是 `Vector(settings.embedding_dimensions)`，配置默认常见为 1024（以 `.env` 为准；README 示例也强调必须与模型输出一致）。索引时 `OpenAICompatibleEmbeddingProvider` 请求体带 `dimensions`；本地哈希实现 `LocalHashEmbeddingProvider` 也会按同一维度吐向量。  
**换模型或换维度，必须清空并重建索引。** 这不是运维建议，是线性代数事实：不同维度的向量无法在同一列做余弦距离比较；维度错了要么写入失败，要么检索分数无意义。面试若被问「为什么不能热切换 Embedding 模型」，答案就是：**维度与向量空间是契约，不是配置项上的字符串替换。**

### 4.2 租户隔离

业务数据行带 `tenant_id`。API Key 解析出租户后，请求体 **不再**传 `tenant_id`（防止客户端伪造）。知识库查询一律 `get_by_id_and_tenant`；向量 / BM25 检索 scope 也强制 `tenant_id` 过滤。这是逻辑隔离，不是每租户独立数据库的物理隔离——要诚实说清。

### 4.3 异步索引

上传接口立即返回 `status=PROCESSING`，真正的解析 / 切块 / Embedding / 写 pgvector / 写 ES 在 Celery Worker 执行。未起 Worker 时，文档会一直 PROCESSING——README 写得很直白。这是故意的：**长耗时与请求生命周期解耦**，避免 HTTP 被 Embedding 批次拖死。

### 4.4 依赖可降级，但「完整模式」不能静默 skip

Hybrid 下一路失败可退到另一路，并在 metadata 标 `degraded`；Rerank 失败可回退原序；Query 改写失败回退原话。但 **双路都失败要报 `RETRIEVAL_FAILED`**，不能假装「没检索到」。CodingFlow 在 `FULL_MODULES=true` 时，缺 `RAG_API_KEY` 直接 `FullModulesError`，不允许演示式 skip。教学半残可以，完整联调链路必须诚实失败。

### 4.5 索引版本与构建互斥

知识库正在 `building` 新版本时，禁止改文档（`SYSTEM_BUSY`）。检索只能打 `active` / `ready` / `archived` 状态的版本。切块策略、retrieval_text、图关系这类变更，通过新版本构建 → ready → activate 切换，而不是原地覆盖后祈祷读一致。

---

## 五、分层架构：API / Service / Provider / 存储

我按答辩习惯把系统拆成五层，并说明「谁不该知道谁」。

### 5.1 接入层（FastAPI）

`app/main.py` 挂载 `/api/v1` 路由，统一 `code/msg/data` 响应；`AppError` 转业务错误码；校验错误与未处理异常分开处理。中间件做请求日志，并可挂 `FlowRunTokenMiddleware` 以支持 CodingFlow 出站 run token。鉴权开启时，业务接口要求 `Authorization: Bearer rk_live_...`。

接入层 **不**做切块，**不**算 RRF，**不**调 Embedding。它只做协议适配、鉴权、把 DTO 交给 Service。

### 5.2 业务服务层（Services）

核心包括：

- `IndexingService`：文档记录创建、解析、切块、向量化、双写；  
- `RagService`：租户策略解析、多库召回、hybrid 编排、rerank、证据编排入口；  
- `RetrieveOnceService`：一次确定性检索通道（供普通 retrieve 与 Research 复用），不含配额记账与 evidence LLM（由上层决定）；  
- `HybridSearchService`：纯 RRF 融合，无 IO；  
- `IndexVersionService`：版本创建 / 重建 / 激活 / 删除；  
- `ResearchService` 及 planner / decider / supplement / finalizer / fusion；  
- `ContextExpansionService` / `GraphCandidateExpansionService`；  
- `FeedbackService`、限流服务等。

服务层掌握业务语义与失败语义；Provider 可替换，服务契约尽量稳定。

### 5.3 Provider 适配层

- Embedding：`openai_compatible` / `local_hash`  
- VectorStore：`PgVectorStore`  
- KeywordSearch：`ElasticsearchKeywordSearchProvider`（IK：`ik_max_word` 索引，`ik_smart` 查询）  
- Rerank：`Qwen3RerankProvider` / `NoopRerankProvider`  
- Query：`QueryProcessorPipeline`（LLM rewrite + 词表同义词）  
- LLM：`OpenAICompatibleLLMProvider` + `LLMRoleRouter`（FAST / STRONG）

Provider 的意义是：**把「HTTP 怎么调」和「检索业务怎么编排」切开**。换百炼、换 DeepSeek、换自建 Embedding，应尽量停在 factory，而不是改 RRF。

### 5.4 存储与任务

| 组件 | 职责 |
|------|------|
| PostgreSQL 16 + pgvector | 文档、chunk、向量、租户、索引版本、关系边 |
| Elasticsearch 8 + IK | 关键词倒排（BM25） |
| Redis 7 | Celery broker / result backend；限流计数也可依赖 |
| Celery Worker | `index_document_task`、`rebuild_knowledge_base_index_task` |
| Langfuse（compose 可选） | 检索可观测与低分反馈导出 |

### 5.5 前端

React 18 + Vite + Tailwind + TanStack Query，做知识库与批量上传控制台。前端不是架构核心，但它强制你把「异步状态 PROCESSING / SUCCESS / FAILED」产品化，而不是只写 curl。

**分层原则一句话：** API 薄、Service 厚、Provider 可替换、存储承认双写现实、异步任务边界清晰。

---

## 六、索引全链路深挖：上传 → 解析 → 切块 → 向量化 → 双写 → 版本

这是答辩必须能「手画」的链路。我按真实代码顺序讲。

### 6.1 上传与文档状态机

`POST /api/v1/documents/upload`（或文件上传路径）经 `IndexingService.create_document_record` / `create_file_document_record`：

1. 校验知识库属于当前租户；  
2. `_ensure_not_building`：若有构建中的索引版本，拒绝修改；  
3. 落 `documents` 行：`status=PROCESSING`（代码里枚举对应 3），`content` 可为原文或空（文件稍后解析）；  
4. `commit` 后立刻返回文档 id；  
5. 投递 Celery：`index_document_task.delay(document_id)`。

状态语义：`1=SUCCESS`，`2=FAILED`，`3=PROCESSING`。客户端（含 CodingFlow）应 poll `GET /documents/{id}`。

### 6.2 Celery 边界：为什么异步、重试什么

`app/celery_app.py` 使用 Redis broker，imports `app.tasks.indexing`。  
`index_document_task`：`max_retries=2`，`default_retry_delay=10`。可重试错误码包括超时、请求错误、Embedding 失败、系统忙；网络类 `httpx` 异常也可重试。不可重试或重试耗尽 → 文档标 FAILED。

这里有一个架构点：**API 进程与 Worker 进程是不同生命周期。** API 挂了，已投递任务仍可被 Worker 消费；Worker 没起，API 仍返回 PROCESSING——这是运维可见的半残，不是静默成功。面试问「为什么不在 FastAPI BackgroundTasks 里做」，答案是：BackgroundTasks 绑在请求进程，扩缩容、重试、多机消费都弱；索引是典型的 **可重试后台作业**，Celery + Redis 更合适。当前部署仍可以是单机双进程，但边界已经按作业系统切开。

### 6.3 解析（prepare）

Worker 进入 `index_existing_document`：若有 `source_file_path` 且需要 reparse 或 content 空，则 `prepare_document_content` 抽文本，写入 `document.content` 与 `source_type`。解析失败 → FAILED，不重试业务空内容。空正文直接 `DOCUMENT_CONTENT_EMPTY`。

### 6.4 结构化切块：不是 naive 按字数一刀切

默认 `MarkdownStructuredSplitter`（`chunk_size` 默认约 800，`chunk_overlap` 约 100，表格按 `table_max_rows_per_chunk` 拆）。它按标题层级建 section，区分 prose / list / code / table，并生成：

- `heading_path`、`section_id`、`parent_section_id`、`order_index`；  
- 低信息量块过滤（`is_low_information_content`）；  
- `reference_pointer` 类块：关联规则指针，**不参与语义检索向量**（写零向量进 PG，供图/关系使用），searchable 块才 Embedding。

对非 legacy 索引版本（默认 `DEFAULT_INDEX_VERSION = "v2"`），检索文本不是裸 `piece.text`，而是：

```text
文档：{title}
章节：{heading_path}
正文：{content}
```

即 `build_retrieval_text`。这样 Embedding 与（可选）ES `retrieval_text` 字段都带上文档与章节上下文，缓解「切块丢标题导致语义漂移」。

**切块与召回的权衡（面试高频）：**

- chunk 太大：召回准但噪声大，rerank / 上下文膨胀；  
- chunk 太小：字面好打，但答案跨段时 Recall 掉，需要邻居扩展 / 图扩展补；  
- overlap：提高边界召回，增加重复与索引体积；  
- 按标题切：结构化文档（政策、规范）收益大；纯散文收益有限。

本仓选择「Markdown 结构优先 + 字数约束 + overlap + v2 retrieval_text」，并允许策略变更后整库 rebuild，而不是假装一次切块永远正确。

### 6.5 向量化与写 pgvector

`embedding_provider.embed_texts(texts)` 按 `EMBEDDING_BATCH_SIZE` 批处理。成功后 `PgVectorStore.add_chunks` 写入 `chunks` 表，列含 embedding、metadata、index_version 等。相似度检索使用 **余弦距离** `cosine_distance`，返回时 `score = 1 - distance`。过滤 `reference_pointer`，避免指针块污染近邻。

关于 ANN：pgvector 在小中规模可用精确或 IVFFlat/HNSW（取决于扩展与索引创建）。本仓代码路径强调的是 **cosine 相似度检索 API**；生产若数据量到百万级 chunk，需要单独谈索引类型与 recall/latency 权衡——当前工程重点是契约与正确性，而不是宣称已经做过超大规模 ANN 压测。诚实边界：教学与中小知识库可跑；超大规模检索运维是演进项。

### 6.6 异步写入 Elasticsearch

同一批 searchable chunks，若配置 `KEYWORD_SEARCH_PROVIDER=elasticsearch`，则 `keyword_search_provider.add_chunks` bulk 写入。索引 mapping：`title`/`content`/`retrieval_text` 用 IK；`tenant_id`/`kb_id`/`chunk_id`/`index_version` 等为 keyword。  
**双写现实：** PG 与 ES 不是分布式事务。代码路径是在同一索引函数里先后写；ES 失败会抛 `KEYWORD_SEARCH_ERROR`，可导致整次索引失败（文档 FAILED 或重试）。这比「PG 成功 ES 失败却标 SUCCESS」更安全，但运维仍要面对：重建、delete_by_query、版本清理。Hybrid 检索期一路失败可降级，是 **读路径** 的韧性；**写路径** 更倾向失败可见。

### 6.7 索引版本：v1 legacy 与 v2 contextual

`LEGACY_INDEX_VERSION = "v1"`，`DEFAULT_INDEX_VERSION = "v2"`。  
v2 启用 retrieval_text、section 图字段、上下文扩展与图候选注入；v1 保持旧行为以便兼容。  
重建流程：`queue_rebuild` → 创建 `building` 版本 → Celery `rebuild_knowledge_base_index_task` → 对 SUCCESS 文档 `index_document_version` → 重建 reference relations → 状态 `ready` → 人工/接口 `activate` 切换 `knowledge_bases.active_index_version`，旧 active 变 `archived`。失败则清理该版本 chunk / relation / ES，标 `failed`。

**为什么要版本？** 因为切块、embedding 模型、关系边一旦变更，不能在用户无感的情况下原地打补丁；版本让你能 **构建新世界、验证、再切流**，并且 Research 固定打 `index_version=v2`，避免和旧数据语义纠缠。

### 6.8 删文档与 reindex

删文档要同时清 PG chunk 与 ES；reindex 仅允许 SUCCESS/FAILED，PROCESSING 中不可操作。切块策略上线后，**旧文档不会自动变**；需要 `scripts/reindex_knowledge_base.py` 或版本重建。这是「索引是派生物，正文是事实源」的体现：`documents.content` 仍在，可 purge 后重放。

---

## 七、检索模式深挖：vector / bm25 / hybrid + RRF

### 7.1 总编排（RetrieveOnce）

普通 `RagService.retrieve` 顺序大致是：

1. 解析 plan / profile → 得到生效 mode、top_k、rerank、query、evidence 开关；  
2. 限流（QPS + 日配额）；  
3. Query pipeline → `search_query`；  
4. `RetrieveOnceService.execute`：  
   - `_retrieve_multi_kb`（vector / bm25 / hybrid）；  
   - 空结果语义 `no_indexed_chunks` vs `no_chunks_matched`；  
   - 候选过滤；  
   - 可选图候选扩展；  
   - 可选 rerank；  
   - 可选上下文扩展；  
5. 可选 Evidence orchestration；  
6. 记成功配额、组装 metadata。

`RetrieveOnceService` 被 Research 并行检索复用，保证「单次检索通道」确定性，避免 Research 与普通 retrieve 各写一套召回。

### 7.2 向量检索原理（口述版）

Embedding 把 query 与 chunk 映射到同一向量空间。余弦相似度度量方向相似性，对长度不那么敏感。语义相近、字面不同的句子更可能靠近。失败模式：维度不一致；模型漂移未重建；短 query 语义过宽导致「主题相关噪声」。

多库时，`similarity_search_scope` 用 `OR (kb_id=X AND index_version=Vx)` 组成 scope，一次查询跨库取 top_k，再在融合层处理。这比「每库查一次再在 Python 里硬拼」少一轮往返，也让全局 RRF 有统一候选池基础。

### 7.3 BM25 / 倒排索引原理（口述版）

倒排索引：term → 帖子列表（chunk）。BM25 基于词频、逆文档频率与文档长度归一，给「字面相关」打分。本仓 ES 查询带 tenant 与 kb/version 过滤；中文靠 IK 分词。`ik_max_word` 细切利于召回，`ik_smart` 智能切利于查询——这是经典中文检索配置。

失败模式：分词切不开专有词；同义未进词表；用户口语与公文用词不一致。

### 7.4 为何双路，以及 RRF 是什么

双路解决的是 **误差不相关**：向量错的时候关键词可能对，反之亦然。融合若用分数直接加，会遇到「量纲不同」：余弦分在 0~1，BM25 分可能是十几到上百分，不能裸加。

**RRF（Reciprocal Rank Fusion）** 不看原始分，只看排名：

\[
\mathrm{score}(d)=\sum_{r\in R}\frac{1}{k+\mathrm{rank}_r(d)}
\]

本仓 `HybridSearchService.fuse_by_rrf`：以 `(kb_id, chunk_id)` 为键合并；`FIXED_RRF_K = 60`（命名档位强制，custom 传入也被掰回 60 并打 deprecate 日志）。两路都命中标 `retrieval_source=hybrid`，单路则标 vector/bm25。排序键：RRF 分降序 → hybrid 优先 → 更好单路名次 → kb_id / chunk_id 稳定排序。

**为什么 k=60？** 这是 Cormack 等人常用默认，平滑极端第一名的权重；本仓通过评测固化为常量，避免每人调 k 造成不可比实验。

Hybrid 实现细节：`asyncio.gather` 并行跑 vector 与 bm25；**一路失败则降级为另一路结果并标 degraded**；两路都失败才整体失败。这是读路径韧性的核心。

### 7.5 空结果语义

空不等于系统坏了：

- `no_indexed_chunks`：库是空的或版本下无 chunk——应去查索引是否完成；  
- `no_chunks_matched`：有索引但没命中——应查 query、词表、模式是否合理。

把这两种混成「检索挂了」，排障会走错方向。

### 7.6 多知识库融合

`kb_ids` 数组联合检索：各库版本组成 scope，融合在全局 RRF；每条结果带 `kb_id`/`kb_name`。配额上一次多库 retrieve 仍计 1 次日检索。套餐：`free` 仅单库，`standard` 最多 3，`pro` 最多 5，超限 `20013`。  
评测报告提醒：多库有独立归档结果，单库三档决策不自动外推到多库——这也是诚实边界。

---

## 八、Query 侧：改写、同义词、pipeline

`QueryProcessorPipeline`：

1. 若启用 rewrite：`LLMRewriteQueryProcessor` 把口语改成更利检索的句子；失败则 degraded，回退原话；  
2. 若 `synonym_enabled`：按知识库 `settings.synonyms` 做扩展，**不耗 LLM**；  
3. 输出 `effective_query` / `search_query`，写入 metadata.query_processing。

**何时该做：** 口语严重、同义多、Quality 档追求精度；Research 反而固定关闭 query rewrite，把分解交给 Planner，避免双重改写互相打架。  
**何时有害：** 改写引入错误实体；扩同义词把 query 污染成「大杂烩」导致 BM25 漂移；在 Speed 档叠加 LLM 只增加延迟与费用。  
命名档位：`speed`/`balanced` 默认不改写；`quality` 开 rewrite；词表同义词在 preset 里默认关，可按 kb 配置后在 custom / 显式选项打开。

精排 query 的细节（优化二十结论）：Quality 应用 **rewrite 后的 search_query** 做 rerank，比混用原话更利于 Precision。改写失败自然回退原问题。

---

## 九、Rerank：Qwen3 与 noop

召回解决「候选够不够」，精排解决「前 K 是不是真能当证据」。

- `NoopRerankProvider`：保持召回序，截断 top_n；  
- `Qwen3RerankProvider`：调百炼兼容 `/reranks`，带严格中文 instruct（提高直接可答、规则、金额、条件；压低仅主题相似与重复）；最多 50 候选，单块截断约 1024 字；超时与配置缺失抛错。

`RagService._maybe_rerank`：开启时调用 Qwen3；**异常则降级为原序截断，metadata.degraded=true**，不把整次 retrieve 打失败。这是因为精排是增强，不是事实源本身。

代价：额外 HTTP、费用、P95 上升。优化二十显示 Qwen3 单次重排平均约数百毫秒量级；端到端还要加在 hybrid 之上。所以 plan 上 free/standard 默认不允许 rerank，仅 pro 的 quality / 显式能力开放。

---

## 十、Research / Evidence 编排

### 10.1 普通 Evidence Orchestration

在 retrieve 末尾可选开启：LLM 不回答问题，只把 query 拆成 aspects，并从候选里挑 core/supporting 证据，产出 `EvidencePack`。候选池有上限，输出有字符预算；失败则 degraded，pack 可为 None。它解决「召回了很多，但生成仍不知道引用哪几条」。

### 10.2 Research：有界多轮证据研究

`ResearchService` 固定契约（与三档 preset **隔离**）：

- profile 校验走 quality 权限，但实际检索强制：hybrid、候选 20+20、RRF k=10、rerank top 10、index_version=v2、关闭 evidence_options 与 query rewrite；  
- 流程：Planner → 并行检索 → 候选融合 → Decider →（可选）Supplement → Finalizer；  
- 限额：`MAX_RESEARCH_ROUNDS=2`，`MAX_RESEARCH_LLM_CALLS=3`，初始 query≤3，补检≤2，超时默认 90s，候选上限 24 等。

**Planner（FAST LLM）：** 判断问题类型，拆 aspects，生成初始检索 queries。  
**并行检索：** 复用 `RetrieveOnceService`，多 query 并发。  
**Fusion：** 跨 query 候选融合（研究侧 RRF k 更小，更强调名次）。  
**Decider（FAST）：** 看证据是否 complete；产出 missing aspects 与 next_queries；若 complete 则 `stop_reason=evidence_complete`。  
**Supplement：** 第二轮补检，再融合；可能因重复 query、无新证据、超时、达最大轮次停止。  
**Finalizer（STRONG）：** 基于证据包生成 answer；预算耗尽或超时可跳过，保留 fallback pack。

**何时触发 Research：** 多要点、需交叉条款、普通单次 retrieve 的 evidence 不足、且租户 plan 允许（pro）。**何时不该：** 简单事实查一句、Speed 场景、预算敏感、索引仍是 v1 legacy。

状态机关键词：`planning / retrieving / deciding / supplementing / finalizing / completed`，以及 stop_reason：`evidence_complete | max_rounds | timeout | degraded | duplicate_query | no_new_evidence | budget_exhausted`。

---

## 十一、多知识库、上下文扩展、图候选扩展

### 11.1 多知识库

前面已述：scope 查询 + 全局 RRF + 结果打 kb 标签 + plan 限流。注意多库词表 / 改写上下文目前以主库 settings 等合并策略为主——复杂租户级词表治理仍是演进点。

### 11.2 上下文扩展（Context Expansion）

对 v2 锚点：取同 section 邻居、父 section 首块、reference 关系指向块，作为 `context` 补充，受每锚点邻居数、补充块数、字符上限约束。legacy v1 不执行。它解决切块过碎导致「答案在隔壁段落」的问题，但会增加返回体积与轻度延迟。

### 11.3 图候选扩展（Graph Candidate Expansion）

在 rerank 前，把关系边与邻居注入候选池（种子上限、注入上限、总候选上限），让精排有机会看到「引用指向的真正条款」。指针块本身不作为语义种子。若全是 v1，则 executed=false。

**边界：** 这不是通用知识图谱推理引擎，而是 **文档结构 + 显式 reference 边** 的轻量图。没有边、切块没 section，就谈不上图增强。

---

## 十二、租户与策略：plan / profile / 配额

### 12.1 Plan

`free | standard | pro`：

| 能力 | free | standard | pro |
|------|------|----------|-----|
| profiles | speed | +balanced/custom | +quality |
| hybrid | 否 | 是 | 是 |
| rerank / evidence / rewrite / research | 否 | 否 | 是 |
| 日检索 / QPS / 库数 | 低 | 中 | 高 |

超限错误：`20013` 功能不允许，`20014` 配额用尽，`20005` QPS 超限。

### 12.2 Profile

- **speed**：vector，召回宽一点再截断到 5，关 rerank/rewrite；  
- **balanced**：hybrid 10+10，RRF 60，关 rerank/rewrite——默认档；  
- **quality**：hybrid 20+20 + rewrite + rerank top5；  
- **custom**：可传高级参数，但仍受 plan ceiling；命名档位 **禁止** 同时传高级覆盖字段，防止「口头 balanced、实际 quality」。

系统级开关（`RERANK_ENABLED` 等）还可以二次裁剪：plan 允许但系统关闭 → metadata 带 `disabled_by_system`。

### 12.3 策略的产品意义

不是营销套餐游戏，而是 **把成本与质量显式化**：免费档不能拖垮 Embedding/Rerank 预算；专业档才能开 Research。面试里要把「策略引擎」说成 **多租户差异化服务的控制面**，而不是 if-else 彩蛋。

---

## 十三、评测体系：防止「体感变好、指标变差」

### 13.1 指标

- **排序指标**：nDCG@10（有 qrels 时）、Hit@K / 相关排名类（实验脚本与报告体系）；  
- **RAGAS**：`context_precision`、`context_recall`（需 ground_truth）；  
- **运行指标**：latency p50/p95、应用模型调用次数、降级率、补检率等 diagnostics。

评分实现见 `eval/core/metrics.py`：可对 run 目录做 baseline/candidate 对比，RAGAS 输入去重缓存，避免相同上下文重复花钱。

### 13.2 数据从哪来

- 冻结黄金集，如 `golden_basic_20_v2` / `ecommerce_retrieval.json`；  
- Langfuse 导出低分反馈 → 人工补 ground_truth → 单跑或 merge 进主集。

### 13.3 真实结论举例（来自仓库报告，可在面试引用）

- Hybrid 相对纯向量：在黄金集上 Precision 略升、延迟可降（并行与实现优化后），建议启用；  
- 优化二十收口：Speed/Balanced/Quality 统一最终 Top5；Balanced 追求召回，Quality 追求精度；Qwen3 严格中文 instruct + rewrite query 精排，在消融中 Precision 提到约 0.9658；  
- Hybrid 并行 + HTTP 连接复用：单库实验 P50/P95 明显下降且质量护栏通过；  
- Research 与三档 preset 隔离，避免调档位误伤研究契约。

### 13.4 治理原则

改词表、改 profile、改切块，必须 **同一 dataset 复跑对比**。没有对比报告的「我感觉好多了」，在这个项目里不算数。RAGAS 失败要进报告，而不是假装没评测。

---

## 十四、与 CodingFlow 联调边界

CodingFlow 的 `RagAdapter` 是薄编排：

- 上传本轮 `prd.md` / `api-docs.md` / `audit-report.md`（Librarian 可加 README）；  
- `POST /documents/upload`，title=`{run_id}:{filename}`，带幂等键；  
- 每 2s poll 文档状态，默认最长 120s；FAILED 抛错，超时返回最后状态；  
- 鉴权：`RAG_API_KEY` Bearer，可附 `X-Flow-Token` / `X-Flow-Run-Token`；  
- `FULL_MODULES` 下缺 key 硬失败；非完整模式可配置 skip；  
- 指纹相同且上次成功 → idempotent_skip，防双写。

**检索深度、KB 运维、评测、Research 全部在 rag-center。** Flow 侧 MCP `search_kb` 只是打 retrieve API。面试时一句话说清：  
**CodingFlow 负责「把本轮产物送进中心」；RAG Center 负责「变成可检索证据」。**

半残依赖如何暴露：Worker 未起 → 一直 PROCESSING → Flow 轮询超时或业务侧感知未就绪；ES 挂 → hybrid 降级或索引失败；Embedding 挂 → 索引重试后 FAILED。完整模式要求真实 key 与可达 `RAG_BASE_URL`（常见 `8001`）。

---

## 十五、落地踩坑（真实工程问题）

1. **维度不一致**：改 `EMBEDDING_DIMENSIONS` 或模型未重建 → 写入/检索异常。处理：清库或新版本重建，严禁混写。  
2. **ES / PG 双写不一致**：一端成功一端失败、delete 漏清、版本清理半成功。处理：失败标 FAILED；提供按 document/kb_version 删除；重建优于手工补丁。  
3. **Celery Worker 没起**：上传永远 PROCESSING。处理：启动检查与告警；README 明示。  
4. **Embedding 半残**：超时重试耗尽 → FAILED；检索侧若模型挂，vector 支路失败，hybrid 可降级 bm25。  
5. **把空结果当故障**：先看 `empty_reason`。  
6. **命名档位乱传高级参数**：直接参数错误，需走 custom。  
7. **Research 打在 v1 上**：契约要求 v2，结构字段与图扩展否则名存实亡。  
8. **精排 instruct 过宽**：主题相似被抬上来，Precision 掉——优化二十用严格中文 instruct 修。  
9. **同义词乱扩**：BM25 被污染。词表要克制，并靠评测门禁。  
10. **CodingFlow FULL_MODULES 演示假成功**：禁止；缺依赖要失败。

---

## 十六、局限与演进

**已具备：** 租户逻辑隔离、双路检索与 RRF、异步索引、索引版本、三档策略、Qwen3 精排、Research 有界多轮、上下文/图扩展、离线评测与部分可观测。

**尚未宣称完备：**  

- 大规模分片 / 多区域 / 强一致双写事务；  
- 每租户物理库隔离与完整审计合规；  
- 自动热切换 Embedding 模型；  
- 通用知识图谱推理；  
- 检索结果与生成答案的端到端在线自动质检全闭环；  
- 超大语料下的 ANN 参数体系与 SLA 承诺。

演进方向可以谈：写入 outbox 保证 PG/ES 最终一致；索引构建与检索流量隔离；在线评估与自动回滚档位；更细的成本记账。但答辩时应把演进当 roadmap，不当作已交付。

---

## 十七、面试收束 + 高频追问

### 收束词

RAG Center 是可租户隔离的检索能力中台：文档解析切块 → Embedding → pgvector，并异步进 Elasticsearch；支持 vector / bm25 / hybrid(RRF)；可选 Qwen3 rerank；并演进到 research/evidence 编排与评测闭环。它解决「生成不能只靠摘要硬编，要有可治理的证据供给」，并把维度契约、索引版本、降级语义、套餐策略做成工程问题。它与 HarnessPRD 内嵌轻量 RAG 不是同一套系统；与 CodingFlow 是「薄上传适配 + 厚检索中台」的边界。

### 高频追问速答

**Q：RRF 原理？为何不用分数加权？**  
A：用排名倒数融合，避免不同量纲；双路误差不相关时更稳；k=60 平滑头部。

**Q：为何双路？**  
A：语义与字面互补；hybrid 下一路可降级，两路全挂才失败。

**Q：为何异步索引？**  
A：Embedding/bulk 耗时长，需与 HTTP 解耦；要重试与多 worker；未起 worker 必须暴露为 PROCESSING，不能假成功。

**Q：Research 何时触发？**  
A：多要点、需补检、plan 允许；简单查询用 balanced/speed 更划算。有界 2 轮、3 次 LLM，防费用爆炸。

**Q：切块怎么权衡？**  
A：结构优先 + 大小/overlap；碎了靠 context/graph 补；策略变了走版本重建。

**Q：如何防止体感优化？**  
A：冻结集 + 同配置对比 + Precision/Recall/nDCG/延迟/调用次数护栏。

**Q：和 LangChain 教程版差别？**  
A：中台化、租户与 plan、双存储与版本、失败语义、评测与 Research 有界状态机，不只是调用链包装。

---

## 附录 A：核心数据流（口述可画）

**索引：** Client → API(AUTH) → Document(PROCESSING) → Redis Queue → Celery → Parse → Split → Embed → PG(pgvector) + ES → SUCCESS/FAILED  

**检索：** Client → API → Plan/Profile → RateLimit → QueryPipeline → Vector∥BM25 → RRF → Filter → Graph? → Rerank? → Context? → Evidence? → Response  

**Research：** Planner → Parallel RetrieveOnce → Fusion → Decider → Supplement? → Finalizer → Answer + EvidencePack  

## 附录 B：与「教学版 RAG」对照口令（防止混谈）

若评委提到「你们不是有本地哈希向量吗」：那是 **其他教学项目 / Harness 内嵌路径** 的可降级方案。RAG Center 完整模式以 pgvector + ES + Celery 为准；`local_hash` 仅作为 Embedding provider 的一种可配置实现，不能用来描述「生产检索架构默认形态」。若评委提到 Milvus：本仓主路径是 pgvector，不是 Milvus Lite。

## 附录 C：关键配置与默认值（答辩备忘）

- 检索模式默认可配 `RETRIEVAL_MODE`；产品默认 profile 为 `balanced`  
- `TOP_K` 默认 5；命名档位最终返回统一 5  
- `CHUNK_SIZE`≈800，`CHUNK_OVERLAP`≈100  
- `FIXED_RRF_K=60`；Research 内融合 k=10（研究契约，不等于 retrieve preset）  
- Rerank / Query rewrite / Evidence 均有全局开关与 plan 双门禁  
- Compose：Postgres(pgvector)、ES(IK)、Redis、可选 Langfuse  

## 附录 D：失败语义速查

| 场景 | 行为 |
|------|------|
| hybrid 单路失败 | 降级另一路 + degraded |
| hybrid 双路失败 | RETRIEVAL_FAILED |
| rerank 失败 | 回退原序 + degraded |
| query rewrite 失败 | 原话检索 + degraded |
| evidence LLM 失败 | pack 空/降级，不炸整次（编排增强） |
| research 首轮全失败 | 抛 RETRIEVAL_FAILED |
| 索引 Embedding 超时 | 重试，耗尽 FAILED |
| KB building 时改文档 | SYSTEM_BUSY |
| plan 不支持能力 | 20013 |
| 日配额用尽 | 20014 |
| QPS 超限 | 20005 |

## 附录 E：原理补课——倒排 vs 向量空间（加长口述）

倒排索引回答的问题是：「哪些文档包含这些词」。它把文档看成词多重集合，预先建 term→doc 列表，查询时取交集/并集再按 BM25 打分。优点是可解释、对专名友好、工程成熟；缺点是词汇不匹配就盲。

向量空间回答的问题是：「哪些文档在语义上接近」。它把文本映到 R^d，用余弦或点积找近邻。优点是 paraphrasing；缺点是黑盒、对维度与模型版本敏感、短文本易漂、运维要处理 ANN 近似。

RAG Center 同时要两者，是因为企业知识库的 query 分布本身就是混合的：有人复制粘贴条款号，有人口语提问。RRF 是工程上「不调和分数量纲」的融合手段；Rerank 是对融合后头部列表的相关性再判别；Research 是在仍不够时，用有界多轮改变 query 集合，而不是无限 Agent 循环。

再补一句 ANN：精确最近邻随数据量线性变贵，近似最近邻（HNSW/IVF 等）用图或聚类牺牲一点点 recall 换延迟。本仓以 pgvector 为存储与查询载体，是否创建何种 ANN 索引属于部署优化；架构答辩应强调 **先保证过滤条件（tenant/kb/version）正确，再谈近似**，否则 ANN 再快也会串租户。

## 附录 F：Celery 与「半残系统」教学意义

很多候选人只会说「我们用了消息队列」。更有区分度的说法是：  
异步索引把系统拆成 **在线请求面** 与 **离线构建面**。请求面的 SLO 是快速接收与可查询状态；构建面的 SLO 是最终写入成功或明确失败。半残时（Redis 挂、Worker 停、ES 黄、Embedding 4xx）每一种都应映射到可观察状态，而不是用空数组伪装「没有相关知识」。CodingFlow 的 FULL_MODULES 门禁，是跨仓库贯彻同一诚实原则。

## 附录 G：从评测反推架构是否站得住

如果关掉 hybrid 只留 vector，Recall 掉——说明双路不是摆设。  
如果 Quality 精排 instruct 变宽松，Precision 掉——说明精排是判别器不是装饰。  
如果 Top 返回从 10 收到 5 而前置召回宽度不变，Precision/可用性上升——说明「召回宽、展示窄」是正确产品形态。  
如果 Research 不限额，费用与延迟会打穿——说明有界状态机是架构，不是吝啬。

这些因果链，比背名词更像「做过系统的人」。

---

## 文末自检清单（写作时）

- [x] 与 Harness 内嵌 RAG 划界  
- [x] 索引链路与检索/研究链路均写透  
- [x] RRF / 倒排 / 向量 / Celery / 维度契约 / 降级语义到位  
- [x] 承认教学可跑 vs 生产完备边界  
- [x] CodingFlow 只写联调边界  
- [x] 含评测与高频追问  

（字数统计见下方脚本输出。）
