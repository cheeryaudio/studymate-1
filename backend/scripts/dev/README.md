# 开发调试脚本（非 CI / 非运行时）

手工探测外部 API 或技能匹配，需在 `backend` 目录下用 uv 运行，例如：

```bash
cd backend
uv run python scripts/dev/test_skill_match.py
```

不要将这些脚本当作产品功能或自动化测试的一部分。
