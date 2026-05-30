# Planning RAG

本项目是一个本地单用户 RAG 应用，使用 Vue 3 + FastAPI 构建。它支持上传一个项目文档包，预览解析后的切分结果，并基于当前项目文档进行带引用来源的问答。

## 项目作用

Planning RAG 面向规划报告、政策材料、调研报告等 PDF/TXT 文档。它把“上传资料、解析切分、向量索引、检索调试、带来源问答”放在一个本地应用中，便于检查 RAG 的每一步，而不是只看到模型最终生成的答案。

## 项目优势

- **可检查**：可以在切分预览中查看父块、段落块、表格对象和图像对象，定位 PDF 解析与切分问题。
- **可追溯**：问答结果附带来源对象、文件名、章节和页码，来源内容支持折叠展开。
- **保留原文结构**：检索同一父块中的多个子块时，按原文页码和对象顺序组织上下文，减少答案被相似度排序打乱的问题。
- **适配复杂 PDF**：支持段落还原、跨页表格合并、表格结构化展示，以及图像和图签对象提取。
- **可调试**：检索调试页面展示原始命中、分组结果和最终上下文，便于判断问题来自解析、切分、向量检索还是生成模型。
- **本地数据隔离**：项目数据库、上传文件和向量索引保存在本地；`.env`、`config.yaml`、运行数据和测试文件不会提交到仓库。

## 核心能力

1. 上传一个或多个 PDF/TXT 文件作为项目资料包。
2. 解析正文、标题、表格、图片和图签。
3. 生成 parent chunk、paragraph chunk、table object、table vector 等知识对象。
4. 使用嵌入模型写入 Qdrant，并按项目隔离检索。
5. 通过聊天页面生成带角标来源的回答。
6. 通过切分预览和检索调试页面检查完整 RAG 链路。
7. 删除项目时同步清理 SQLite、本地项目文件和 Qdrant 向量。

## CODE_MAP.md 是什么

[`CODE_MAP.md`](./CODE_MAP.md) 是项目的代码索引。它按“我要修改什么功能”组织关键入口、调用链、配套测试、验证命令和常见风险点，方便后续开发、排查和代码审查快速定位相关模块。

`CODE_MAP.md` 不替代源码。修改功能前仍应阅读对应源码与测试；如果关键模块、调用链或验证方式发生变化，也应同步更新代码索引。

## 环境要求

- Python 3.11+
- Node.js 18+
- 本地可访问的 Qdrant 实例，地址与 `config.yaml` 中配置一致
- 兼容 OpenAI API 的聊天模型接口和嵌入模型接口

## 配置

1. 复制 `config.example.yaml` 为 `config.yaml`。
2. 复制 `.env.example` 为 `.env`。
3. 编辑 `config.yaml`：
   - `llm.chat_base_url`
   - `llm.chat_model`
   - `llm.embedding_base_url`
   - `llm.embedding_model`
   - `llm.embedding_dimension`
   - `qdrant.url`
   - `qdrant.collection`
4. 填写 `.env`：
   - `CHAT_API_KEY`
   - `EMBEDDING_API_KEY`

## 安装后端

```powershell
cd backend
python -m pip install -e .[dev]
```

## 安装前端

```powershell
cd frontend
npm install
```

## 启动 Qdrant

使用你偏好的本地方式启动 Qdrant，然后确认它可以通过 `config.yaml` 中的地址访问。

## 启动后端

```powershell
cd backend
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

健康检查地址：

- `http://127.0.0.1:8000/api/health`

## 启动前端

```powershell
cd frontend
npm run dev
```

应用地址：

- `http://127.0.0.1:5173`

## 基本使用流程

1. 打开前端页面。
2. 上传一个或多个 `.pdf` 或 `.txt` 文件，作为当前项目的文档包。
3. 等待文件状态变为 `indexed`。
4. 打开 `切分预览`，检查解析对象和 chunk 明细。
5. 打开 `聊天问答`，针对当前项目文档进行有依据的问答。
6. 打开 `检索调试`，检查原始命中、分组结果和最终上下文。

## 建议的 TXT 冒烟测试

可以创建一个 `.txt` 文件并写入以下内容：

```text
第一章 项目背景
本项目位于中心城区，规划目标包括完善公共服务设施。

第二章 规划策略
规划策略包括优化慢行系统和提升公共空间品质。
```

预期检查项：

- 上传后会创建一个项目。
- 文件状态变为 `indexed`。
- `切分预览` 能看到 parent chunk 和 paragraph chunk。
- 提问 `规划目标是什么？` 能返回带引用的回答。
- `检索调试` 能看到原始命中、分组结果和最终上下文。

## 测试

后端：

```powershell
cd backend
python -m pytest -q
```

前端：

```powershell
cd frontend
npm test -- --run
npm run build
```
