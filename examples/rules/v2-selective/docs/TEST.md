# TEST · 黑盒验收计划

### TC-01

requirement: REQ-01
preconditions: 数据库初始化完成，商品库存为 5
input: 连续两次提交同一 idempotency_key
expected: 仅扣减 1 次库存，第二次返回 200
deploy_cmd: python -c "import sys; sys.exit(0)"
probe_cmd: python -c "import sys; sys.exit(0)"
read_only_for: coder, fixer (POLICY_DENIED)
