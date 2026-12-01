---
name: ontology-design
description: 设计或校验"本体"（实体/关系/属性/约束），产出 NebulaGraph schema 草案
when: 用户提到本体、Ontology、实体关系建模、图谱 schema、主数据建模时
---

# 本体设计技能

本体不是文档，是**可执行的 schema**：实体=Tag、关系=Edge、属性=属性。
设计好坏直接决定后面查询好不好写。

## 输出结构（按顺序给全）

### 1. 实体（类）
| 名称 | 定义 | 主键/VID 规则 | 关键属性 |
|---|---|---|---|
| Manager | 基金经理 | `M:{姓名}` | company, title |
| Opinion | 一条观点 | `O:{文档hash}-{页码}-{序号}` | content, stance, pub_date |

### 2. 关系（边）
| 边 | 起点 → 终点 | 语义（一句话说清） | 属性 | 基数 |
|---|---|---|---|---|
| publish | Manager → Opinion | 经理发布了这条观点 | pub_date, source | 1:N |

### 3. 约束
- 必填属性、唯一性、时间有效性（`valid_from`/`valid_to`）
- 每条观点必须能溯源到 `Document` + 页码

### 4. 映射（从源数据到本体）
列出：PDF/表格里的哪个字段 → 哪个实体的哪个属性。

### 5. NebulaGrade schema 草案
- `CREATE TAG` / `CREATE EDGE` / 索引 / VID 长度（如 FIXED_STRING(50)）
- 属性名避开保留字（`date` 之类的要改名，如 `pub_date`）

## 检查清单（交付前自检）
- [ ] 每个实体都有**稳定主键**？没有就用确定性 hash，禁止自增 ID
- [ ] 每条关系方向无歧义？一句话能说清"A → B 表示什么"
- [ ] 有没有保留字冲突？
- [ ] 时间属性是否区分"事件时间"和"入库时间"？
- [ ] 每个属性是否有来源/置信度追溯字段？
- [ ] 新增一种关系时，schema 演进成本大不大？

## 交付
- 对话里给表格化设计
- 需要落盘时 `write_file output/ontology.md`
- 业务语义不确定的地方**先问用户**，不要自己发明实体和关系
