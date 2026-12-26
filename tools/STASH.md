# 仓库搜索与批量压缩

从当前客户端复制物品文本，保留原有字形和换行。程序使用 Python 标准库，不下载数据。把下例保存为 `search.json`，在项目根目录运行 `./tools/poe-kit/servers/Scripts/python.exe -B -X utf8 tools/stash_search.py search.json`。

```json
{
  "all": ["最大生命"],
  "any": ["火焰抗性", "冰冷抗性", "闪电抗性"],
  "none": ["已腐化"],
  "limit": 40,
  "positive": ["最大生命\n火焰抗性"],
  "negative": ["最大生命\n冰冷抗性\n已腐化", "闪电抗性"]
}
```

以上是合成样本。请按自己的客户端替换词语和字符上限。每个 `all` 词都必须出现，`any` 中至少有一个出现，`none` 中均不得出现。每个词在单行内匹配，可分布在多行。输入按字面量转义，禁止双引号、控制字符和开头的叹号。程序不翻译词语，也不根据装备数值推断词缀档位。

## 批量输入

- 在 JSON 中加 `"words": "terms.txt"`，每行一词。
- 也可加 `"csv": "mods.csv", "groups": "groups.txt", "field": "Tier_Name", "tiers": ["T1"], "classes": ["Bows"]`。组名文件每行一个词缀组，按组、档、类别精确筛选，后两项可省略。指定的每个档位和每个类别都要在筛选结果中至少出现一次，否则报错。字段支持 Mod_Group、Tier、Item_Class、Tier_Name、Mod_Text 或对应的 group_key、tier、item_class、tier_name、text。只选提示文本里实际出现的字段。
- 文件均用 UTF-8，相对路径以 JSON 所在目录为准。以上两种来源与 `any` 合并去重。程序比较直接列举、公共前缀和公共后缀的结果，也会把适合的单字符分支合并为字符组。超出指定长度时分别按词首、词尾排序并试分批，优先选批次少的方案，同批数选总长度短的方案。不保证全局最短。每批保留必选词与排除词。单词仍超长则报错，不截断。
- 按顺序分别搜索 `queries` 中的每一条，取并集。多批时 `query` 为空，`length` 为最长一条的字符数。样本不符返回非零退出码，`failed_indices` 从 0 开始。没有正反例时仅生成搜索词。
- 本地验证使用 Python 的逐行忽略大小写匹配。每次交付仍需在游戏中抽查引号、转义、大小写、长度和误命中。不会生成自动出售、洗装或分仓操作。

运行 `./tools/poe-kit/servers/Scripts/python.exe -I -B -X utf8 -m unittest discover -s tools -p "test_stash*.py"` 验证筛选、压缩及分批行为。
