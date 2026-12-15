# Discordのリリース通知

screenshot_pokeと同じ形式の埋め込みで、この配布リポジトリのリリース情報を送信します。

## 初回設定

1. 通知したいDiscordチャンネルの「チャンネルを編集」→「連携サービス」→「ウェブフック」でURLをコピーします。既存のWebhookも使えます。
2. [このリポジトリのActions Secrets](https://github.com/5h1gerun/raid-note-releases/settings/secrets/actions)で「New repository secret」を選択します。
3. Nameを **DISCORD_WEBHOOK**、SecretをコピーしたURLにして保存します。

Webhook URLをREADME・ソース・Issue・ログへ記載しないでください。別のリポジトリに登録されたSecretの値はGitHubから読み出せません。このリポジトリにも登録が必要です。

## 通知される内容

- 投稿者：GitHub • Releases
- 見出し：🚀 公開、✏️ 更新、または🧪 プレリリース
- リリース名、リンク、改行と箇条書きを保った更新内容（最大6項目・1000文字）
- Repository、Tag、配布ファイルへのリンク（先頭3件）
- リリース作者のアバター、公開日時、action

更新内容の`#`・`##`などのMarkdown見出し記号を除き、Discord標準の本文サイズで表示します。リリースページの本文自体は変更しません。
本文内の重複したリリース名を除き、長い場合は行の途中で切らず「続きはリリースページへ」を付けます。

送信対象は公開リリースのみです。下書きは通知しません。正式版・プレリリースの初回公開は`published`イベントに統一し、重複通知を抑えます。
本文またはタイトルの編集でも通知しますが、公開後90秒以内の編集や、添付ファイルだけの変更は通知しません（screenshot_pokeと同じ抑制）。公開時点で配布ファイルがそろうよう、下書きへファイルをアップロードしてから公開してください。

通知ワークフローを含むmainを基点に、今後のリリースタグを作成してください。導入前のタグは変更しません。過去のリリースの通知確認には下記の手動実行を使えます。

@everyoneなどのメンションは無効です。Webhookの送信エラーはActionsを失敗にし、URLやトークンをログへ出しません。Discordが明示的に429を返した場合だけ最大2回再試行します。タイムアウトなど受信結果が不明なときは重複回避のため自動再送しません。

## 確認方法

[Actions](https://github.com/5h1gerun/raid-note-releases/actions/workflows/discord-release.yml)の「Notify Discord on Release」→「Run workflow」で、タグ（例：`v1.1.1`）を指定します。

- **dry_runをON（既定）**：Discordへ送信せず、Summaryに実際のリリースから作った通知内容を表示します。Secret未登録でも確認できます。
- **dry_runをOFF**：指定した公開リリースの通知を実際に1件送信します。過去のリリースを再通知する場合だけ使用してください。

GitHub Actionsの`GITHUB_TOKEN`でリリースを作成する別ワークフローを導入した場合、そのイベントでは通知ワークフローが起動しないことがあります。その際はリリース作成ジョブから通知処理を呼び出す構成へ変更してください。現在の`gh release`による公開方法に変更はありません。

仕様：[GitHub releaseイベント](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#release)、[Discord Webhook](https://docs.discord.com/developers/resources/webhook#execute-webhook)。
