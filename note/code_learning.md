### `@staticmethod`的作用是什么？
- 普通方法：`@staticmethod`意思是静态方法，作用是可以不用创建实例直接调用（什么都不绑定）
- 普通方法：参数需要用self绑定到实例
- 类方法：这个方法和类有关，但不依赖于某个具体实例（常见于工厂方法）
    ```
    def method(cls):
        cls.something
    ```
