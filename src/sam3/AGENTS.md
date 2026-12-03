# SAM3推論の改善

- 目的は精度を維持した推論高速化。現在の目標・測定条件・採否は [README/src__sam3__docs__plan.md](../../README/src__sam3__docs__plan.md) を参照し、過去のFPS目標を現在の課題として固定しない。
- 実行条件は [README/src__sam3__docs__architecture_rule.md](../../README/src__sam3__docs__architecture_rule.md)。Dockerコンテナ `piper-humble-dev`、コンテナ内 `/ros2_ws/src/sam3` を使用し、ホストは診断のみとする。
- 性能変更では同条件で速度・精度・VRAMを比較する。前処理・初期化・GPU転送・推論・可視化保存の影響を区別し、コマンドと条件を [README/src__sam3__docs__log.md](../../README/src__sam3__docs__log.md) に残す。
- 許可された範囲の計測・実装・検証・修正まで自律的に完了する。実験を続ける範囲は依頼と完了条件で決める。
- 継続的な実験の計画更新は [README/src__sam3__docs__PLANS.md](../../README/src__sam3__docs__PLANS.md)、候補の比較は [README/src__sam3__docs__improvement.md](../../README/src__sam3__docs__improvement.md) を必要時に参照する。
