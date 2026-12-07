# 変更は逐次 commit して push する

このリポジトリへの修正は、変更の単位ごとに commit し、その都度 remote へ push する。複数の修正を溜めて一度に commit しない。

- 秘密情報（`.env`、認証情報、トークン）は commit しない
- commit message は既存の履歴の文体に合わせ、なぜ変えたかが分かるように書く
- force push は求められない限りしない。`main` への force push はしない
- ユーザーが「コミットしない」「push しない」と明示した変更には従う
