# BasicToolSkill

## 作用

提供轻量级上下文查询能力，当前主要用于演示或模拟：天气、用户位置、用户 ID、当前月份。

## 包含工具

- `get_weather(city: str) -> str`
- `get_user_location() -> str`
- `get_user_id() -> str`
- `get_current_month() -> str`

## 适用场景

当任务需要基础上下文信息，并且允许使用模拟数据时调用。

## 注意事项

当前实现返回模拟数据，不适合用于真实生产环境的实时天气、定位或身份认证。
