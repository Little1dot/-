# 知识整理

## Transformer整理

### 
- 提出：2017 - google - 《attention is all your need》
- 核心架构：
  1. Encoder：input -> MuitiHeadAttention -(Add & Norm)> Feed Forward(FFN) -(Add & Norm) > output
  2. Decoder: input -> Masked-MultiHead-Atttention -(Add & Norm)> Cross-Attention -(Add & Norm)> Feed Forward -(Add & Norm)> output

#### 核心知识点：
  1. self-attention: Q：当前token问的是上面 K：当前token展示的标签 V：每个token实际内容
  2. Muilt-head: 将维度分成多个头，每个头分别训练，关注并学习一种关系，最后通过线性层合并，训练量和单头基本一致
  3. Masker-selfattention：decoder是自回归生成任务，也就是预测生成下一个token。self-attention的双向关系，不满足训练要求，因此通过加上一个casual mask(因果掩码)，也就是一个上三角矩阵，对于当前训练的token，其后续的token全部被遮掩。
  4. cross-attention：用于联系encoder和decoder，对于cross-attention，训练用到的Q来自于encoder，而K，V来自于masked-attention的输出
  5. FNN：前馈神经网络：引入非线性，扩大模型容量（注意attention部分只是用于立即文本，训练的部分还是基于Add & Norm和FNN）
  6. Add & Norm：= LayerNorm(x + sublayer(x))，其中layernorm为层归一化，用于稳定每一层的激活分布，Add为残差连接，解决了梯度消失的问题。
   现在迭代为x+sublayer(layernorm(x))
  7. KV Cache：在decoder的masked训练中，下一个token的训练依赖于上一个token的K和V（也就是每一步都要计算前置序列的attention），因此可以通过缓存KV提高训练的速度，但代价就是显存的占用高。
   针对这个问题，有几种优化路线：1. 针对attention：MQA、GQA，MQA设置h个Q头，Q头共享KV，有效降低显存占用，但训练效果也变差。GQA则是折中方案，分成h和Q头，但其中h/n个头共享一个KV。  2. VLLM / Paged Attention
   
#### 相关其它内容
- MOE：将一个FNN分成N个并行的FNN，通过门控系统（路由器）决定去那几个专家
- Tokenizer：切分太细序列的长度太长，而且太粗词表太大且，目前多用字词级切分：包括BPE（从字符开始，合并高频相邻pair）、wordpiece
- 位置编码：attention 天生无序（点积），因此通过算出位置向量,直接加到 token embedding 上，让其获得位置信息。
  Rope：具体来说,对位置为 m 的 token,把它的 query/key 向量按二维一组拆开,每组 (x₁, x₂) 在二维平面上旋转一个角度 mθ，不同的维度对用不同的频率 θᵢ = 10000^(-2i/d),低维转得快,高维转得慢——和正弦位置编码思路类似。
  ![alt text](image.png)