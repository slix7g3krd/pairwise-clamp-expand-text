# pairwise-clamp-expand-text

## 领域

应用开发

## 主题

多行省略与展开收起

## 说明

截断按行数与宽度、按钮按容器定位、状态按条目键。

## 目录

- `web/__init__.py`
- `web/clamptext.py`：15 个待实现函数，当前全部抛出 `NotImplementedError`
- `tests/test_clamptext.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

初始状态：15 个用例全部失败。
