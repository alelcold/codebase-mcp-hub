---
flow_id: quest-reward
entry: AcceptQuest
condition: response.success
event: RewardGranted
symbols: ApplyReward
verified_commit: unknown
---
# 任務獎勵

## 入口
玩家接受任務後，由 AcceptQuest 送出請求。

## 條件
只在 response.success 成立時處理獎勵。重試與離線分支待確認。

## 完成事件
RewardGranted 事件交由 ApplyReward 更新點數。事件綁定需另行驗證。
