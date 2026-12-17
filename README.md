# Quipu

Quipuは、Ollamaを利用してローカルLLMと会話できるMastodon Botです。

## 主な機能

- Mastodon Streaming APIによるリアルタイム応答
- メンションへの自動返信
- Ollamaを利用したローカルLLM応答
- HTML・メンション除去
- 自己返信防止
- 空メッセージの無視
- サーバーホワイトリスト
- レートリミット
- ログ出力
- タイムアウト・接続エラー時の例外処理

## ディレクトリ構成

```
quipu/
├── config.py
├── config.yaml
├── logger.py
├── mastodon_client.py
├── ollama_client.py
├── personality.txt
├── quipu.py
├── test_quipu.py
├── requirements.txt
└── logs/
```

## 必要環境

- Python 3.12+
- Ollama
- Mastodon Access Token

## セットアップ

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`config.yaml`を編集し、以下を設定してください。

- Mastodon URL
- Access Token
- Ollama URL
- 使用するモデル

`personality.txt`を編集し、以下を設定してください。
- Ollamaとの対話の際に使うデフォルトプロンプト（人格設定など）

## 起動

```bash
python quipu.py
```

## 今後の予定

- 会話履歴対応
- 管理者コマンド
- Docker対応

## systemdによる常駐化

### サービスファイルの作成

`/etc/systemd/system/quipu.service`

```ini
[Unit]
Description=Quipu Mastodon Bot
After=network.target

[Service]
Type=simple
User=root ##環境によって変えてください
WorkingDirectory=/root/quipu ##環境によって変えてください
ExecStart=/root/quipu/.venv/bin/python3 /root/quipu/quipu.py ##環境によって変えてください
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### サービスを有効化

```bash
sudo systemctl daemon-reload
sudo systemctl enable quipu
sudo systemctl start quipu
```

### 状態確認

```bash
systemctl status quipu
```

### ログ確認

```bash
journalctl -u quipu -f
```

### サービス停止

```bash
sudo systemctl stop quipu
```

### サービス再起動

```bash
sudo systemctl restart quipu
```

## LAN上のOllamaを使う場合

- Quipuは許可されたメンションの処理時だけOllamaに問い合わせる。起動時のモデル読み込み、定期通信、常駐時間の指定は行わない。
- config.yaml の ollama.think は false。connect_timeout は3秒、read_timeout は240秒。接続不能時は「……まだ寝ています。」、タイムアウト時は「zzz...」と返信する。PCの復帰後は次のメンションで再度接続する。失敗した依頼は自動再送しない。
- 通知受信と返信は別スレッドで行う。AIの同時実行は1件、待機は8件まで。キューが満杯なら新しい依頼を見送り、5分を超えて待機した依頼は破棄する。再起動時は処理中・待機中の依頼が失われる。
- 同じユーザーの連続依頼は待機・処理中および返信成功後の rate_limit.interval 秒間は受け付けない。自分とbotを除外し、返信の公開範囲を引き継ぐ。直近1024件の返信済み投稿IDをメモリに保持し、送信時にも投稿IDに基づく冪等性キーを渡す。
- ストリーム切断後は5、10、30、60秒の順で待って再接続し、以降は60秒ごとに試す。60秒以上の接続で間隔をリセットする。認証拒否の場合は300秒待つ。切断中の通知の遡及取得は行わない。
- ログには新たな質問や回答の本文を記録しない。logs/quipu.log は約2MBごとに切り替え、旧ログを3個保持する。以前のログは本文を含む可能性がある。
- 動作確認は設定済みのプロジェクトディレクトリで .venv/bin/python3 -B -m unittest -v test_quipu を実行する。外部への投稿と推論はテスト用の応答で代替する。

![AI Slop 100%](https://img.shields.io/badge/AI%20Slop-100%25-green)
