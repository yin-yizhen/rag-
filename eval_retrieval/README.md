# Retrieval Evaluation Data

本目录用于召回精确度评估，不属于后端或前端业务代码。

当前标注文件：

- `eval_questions.csv`

标注来源：

- 项目：`13`
- 文件：`test.pdf`
- 数据库：`data/app.db`
- 标注依据：当前已入库的 `knowledge_objects.object_id`

使用方式：

1. 启动后端和 Qdrant。
2. 用评估脚本逐行读取 `eval_questions.csv`。
3. 对每个 `question` 调用：

```text
POST http://127.0.0.1:8000/api/projects/13/debug/retrieve
```

4. 从返回的 `contexts` 提取 `object_id`、`page_start`、`heading_path`。
5. 与 `expected_object_ids` 对比，计算：

- Hit@1
- Hit@3
- Hit@5
- Recall@6
- Precision@6
- order_ok

注意：

- 如果重新上传同一 PDF 或重建索引，`object_id` 可能变化，需要重新生成本 CSV。
- `expected_object_ids` 使用分号分隔。
- 表格题优先标注 `table_object` 的 `object_id`。
- 跨章节综合题可以标注多个段落对象。
