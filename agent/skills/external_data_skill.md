# ExternalDataSkill

## 作用

封装外部业务 CSV 数据的懒加载与查询能力。

## 包含工具

- `fetch_external_data(user_id: str, month: str) -> str`

## 适用场景

当用户需要查询某个用户在指定月份的设备使用记录、效率、耗材或对比数据时调用。

## 返回格式

命中时返回记录字符串；未命中时返回空字符串。

## 注意事项

- `month` 参数格式应为 `YYYY-MM`。
- CSV 路径来自 `config.yaml` 的 `agent.external_data_path`。
- 数据只在首次调用工具时加载。
