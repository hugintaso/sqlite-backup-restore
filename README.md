# SQLite バックアップ・復元（ローカル試作）

Python標準ライブラリだけで、SQLiteのデータベースを別ファイルにバックアップし、そこから新しいファイルへ復元します。手元のデータを差し替えるツールではありません。

Python 3.10以上。空の作業フォルダーで、最初に架空のサンプルを作ってから以下を実行します（Windowsで必要なら `python` を `py` に置き換えてください）。

```text
python -c "import sqlite3; db=sqlite3.connect('sample.db'); db.execute('CREATE TABLE example (id INTEGER)'); db.execute('INSERT INTO example VALUES (1)'); db.commit(); db.close()"
python sqlite_snapshot.py backup sample.db sample-backup.db
python sqlite_snapshot.py restore sample-backup.db sample-restored.db
python -m unittest -v
```

- 復元後も元のDB・バックアップは残ります。出力先やそのSQLite補助ファイルが既にあれば上書きしません。
- SQLiteのバックアップ機能を使用し、作成したコピーの整合性を確認してから完成ファイルを作ります。整合性チェックは中身が業務上正しいことまでは保証しません。
- 出力先はハードリンクが使えるローカルファイルシステムと、自分だけが書き込める既存フォルダーを使ってください。非対応の場合は安全のため停止します。実データで利用する際は読み取りに使う別のアプリを含め入出力先の管理が必要です。復元先を別プロセスが同時に使う運用には対応していません。
- WALモードではコミット済みの内容が対象です。入力DB本体には読み取り専用で接続します。WALモードでは、SQLiteによる補助ファイルの読み書き・共有メモリの調整があり得ます。補助ファイルへのアクセスもできる環境が必要です。添付DBは対象外です。
- 定期実行、暗号化、既存DBとの差し替え、クラッシュ時の保存保証は対象外です。テストは都度、架空データで新しい一時DBを作ります。ネットワークは使いません。
