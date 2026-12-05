# Leads Collector

Collects B2B leads (companies, shops, clinics, factories…) for any country and activity from open map data,
business registries and place APIs, merges them, removes duplicates, scores them A–D and writes a CSV.

## Run it on your computer

1. Download the project: on GitHub, **Code → Download ZIP**, then unzip it. Or clone it with
   `git clone https://github.com/kareemmohamedswe/Data-Collector.git`.
2. Open the folder and start the file for your system:

| System | Start file | How |
|---|---|---|
| Windows 10 / 11 | `Start-Windows.bat` | Double-click it. If Windows shows “Windows protected your PC”, click **More info → Run anyway**. |
| macOS | `Start-Mac.command` | Double-click it. The first time, macOS may refuse to open it: right-click it, choose **Open**, then **Open** again. |
| Linux | `Start-Linux.sh` | Run `./Start-Linux.sh` in a terminal opened in the folder, or right-click it and choose **Run as a program**. |

3. Your browser opens the app at `http://127.0.0.1:3000`. **Keep the window that opened**: it is the app.
   Close it, or press **Ctrl+C** in it, to stop.

The first start downloads what the app needs, and takes a few minutes. Later starts take seconds.
- **Node.js**, if your computer doesn't have version 20.19 / 22.12 or later.
- **Python** with its packages, in the project folder; nothing is installed on the rest of the system.
- The interface's packages, which are then built.

The only requirement is an internet connection. Windows needs Windows 10 (1803) or later, which comes with
`curl` and `tar`.

- **Where the data goes:** runs, downloads and the CSV files are kept in the `data` folder inside the project.
  Delete it to start over.
- **Updating:** download the new version (or `git pull`) and start it the same way. Whatever changed is rebuilt
  on start.
- **Who can reach it:** only this computer. The local app has no password, so it listens on `127.0.0.1` only.

## التشغيل على جهازك

1. نزّل المشروع من GitHub عبر **Code ← Download ZIP** ثم فك الضغط، أو استخدم `git clone`.
2. افتح المجلد وشغّل الملف المناسب لنظامك:
   - **ويندوز:** انقر مرتين على `Start-Windows.bat`. إذا ظهرت رسالة الحماية فاختر **More info ← Run anyway**.
   - **ماك:** انقر مرتين على `Start-Mac.command`. في أول مرة انقر بالزر الأيمن واختر **Open**.
   - **لينكس:** شغّل `./Start-Linux.sh` من الطرفية.
3. يفتح المتصفح التطبيق على `http://127.0.0.1:3000`. اترك النافذة السوداء مفتوحة ما دمت تستخدم التطبيق،
   وأغلقها للإيقاف.

أول تشغيل ينزّل ما يحتاجه التطبيق (Node.js إن لم يكن موجودًا، وبايثون وحزمه، وحزم الواجهة) ويستغرق بضع دقائق،
وبعده يبدأ خلال ثوانٍ. تُحفظ البيانات في مجلد `data` داخل المشروع.

## Development

- `npm run setup` once, then `npm run dev`: the API with reload on port 3001 and the Vite dev server.
- Deploying to Hostinger is described in [DEPLOY.md](DEPLOY.md).
