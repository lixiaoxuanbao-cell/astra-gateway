---
description: 对已完成的开发任务进行代码审查，确保质量
---

# /review — 代码审查流程

在一个任务或一批任务完成后，执行此流程进行代码审查。

## 步骤

1. **读取目标文件**
   完整阅读所有在本批次中新建或修改的文件。

2. **逐函数检查**
   对每个函数/方法，检查以下项：

   | 检查项 | 标准 |
   |--------|------|
   | 函数体 | 有真实逻辑，无 `pass`/`TODO`/`return None` 占位 |
   | 参数验证 | 至少检查了必填参数是否为空 |
   | 异常处理 | try/except 覆盖了 DB 操作、外部调用 |
   | 日志 | 关键路径有 INFO，错误有 ERROR，含上下文 |
   | 返回值 | 与 docstring 声明一致 |
   | 类型 | 参数和返回值有 type hints |

3. **文件级检查**
   - import 是否完整且正确？
   - 是否有循环依赖？
   - 文件级 docstring 是否清晰？
   - 是否在 `__init__.py` 中正确导出？

4. **集成检查**
   - 新服务是否在调用方正确初始化？
   - 新模型是否在 models/__init__.py 导出？
   - 新迁移脚本编号是否正确？

5. **运行验证**
// turbo
   执行 `python -c "from src.models import *; from src.services import *; print('✅ All imports OK')"` 验证无 import 错误。

6. **汇报发现**
   列出所有发现的问题（如有），并标注严重程度（Critical/Warning/Info）。
