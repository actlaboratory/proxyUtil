# proxyUtil


## 概要

この proxyUtil は、PyPAC をForkし、機能を追加した者です。
ライセンス、および本書にないその他の使用方法については、PyPACのドキュメントを併せてご確認ください。
Fork元のPyPACへの影響が最小限となるように勤めています。


## インストール方法
- pip install https://github.com/actlaboratory/proxyutil/archive/0.2.6.zip


## 追加機能の使用方法

class virtualProxyEnviron():
    このオブジェクトは、PACから取得したプロキシ設定値を環境変数に適用するためのものです。
    def __init__(self, proxy_auth, url):
        ＜パラメータ＞
        proxy_auth = None
            プロキシ認証。デフォルトは認証なし
        URL = https://www.riken.jp/
            このURLと通信するためのPACを自動で取得します。デフォルトは理化学研究所
    def set_environ(self, server, port):
        環境変数をセットします。serverとportを指定して、手動で登録することもできます。
        引数を省略すると、Windowsのプロキシー設定を次の順に確認し、最初に見つかったものを使います。
            1. 手動プロキシー（有効な場合、PACは探しません）
            2. 設定されているPACのURLまたはファイル
            3. WPADによるPACの自動検出（「設定を自動的に検出する」が有効な場合のみ）
        2と3ではネットワークからPACを取得するため、環境によっては数秒以上かかり、その間は呼び出し元のスレッドが止まります。
    def unset_environ(self):
        環境変数の設定を元に戻します。


## 更新履歴

- Version 0.2.6 2026.12.27
	- set_environを引数なしで呼ぶと、PACが不要な場合でも数秒止まることがある問題を修正（#4）
		- 手動プロキシーが有効な場合は、PACを探さないように変更
		- WPADの探索は、Windowsの「設定を自動的に検出する」が有効な場合だけ行うように変更
		- WPADの探索に使うPCの名前を、ネットワークに問い合わせずWindowsから直接取得するように変更。接続ごとのDNSサフィックスは使われなくなる
	- レジストリーにProxyServerの値がないと、PACが設定されていても適用されない問題を修正

- Version 0.2.5 2026.11.26
	- 依存するdukpyのバージョン指定を「0.2系」から「0.2.2以上0.6未満」に変更
		- dukpy 0.2系には32ビット版Python 3.12向けのwheelがなく、ソースからビルドする必要があるため。新しいMSVC（14.52）では、このビルドが内部エラーで失敗する
		- wheelがあり、0.2.3と同じようにPACを評価できることを確認した0.5.1が使えるようにした
		- 0.6.0以降はJavaScriptエンジンがDuktapeからQuickJSに変わり、PACを評価できない（Invalid Result Value）ため対象外とした

- Version 0.2.4 2021.01.13
	- pack取得時のUnicodeDecodeエラーを無視するように修正

- Version 0.2.3 2020.12.30
    - プロキシ情報再設定時、自動で前の設定が削除されるように修正

- Version 0.2.2 2020.12.17
	- レジストリを閉じる際にエラーが出る場合がある問題を修正

- Version 0.2.1 2020.12.09
	- プロキシ情報のレジストリが存在しないときのエラーを修正

- Version 0.2.0 2020.11.23
	- set_environでのサーバ名とポートの直接指定に対応。
	- レジストリに格納されたプロキシ設定の読み込みに対応。

- Version 0.1.1 2020.11.15
	- pyInstaller用fookを追加

- Version 0.1 2020.09.25
    - 初回リリース
