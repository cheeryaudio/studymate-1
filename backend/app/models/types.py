# 可移植列类型：跨 SQLite / Postgres。
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB

# JSON 列：Postgres 用 JSONB（可索引、查询更快），其它方言（SQLite）退回 JSON（落 TEXT）。
# 同一个 type 实例可被多列复用。
JSONColumn = JSON().with_variant(JSONB(), "postgresql")
