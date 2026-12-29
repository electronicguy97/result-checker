# Result Checker

**English** | [한국어](README.ko.md)

A Windows app that checks whether the file your AI bot or scheduled job was supposed to create really showed up on time. With automatic checking on, you get a Windows notification when the file is missing, empty, or can't be opened. It ignores the bot's "done" message and looks only at the files in the folder.

This is a free preview. It is new, and much of it was made with AI. **The app's interface is in Korean only.**

![The list when something is wrong](images/6.png)

## Screens

| Deadline | List | Dark mode |
|---|---|---|
| ![Setting a deadline](images/2.png) | ![List of rules](images/4.png) | ![Dark mode](images/5.png) |

## What it does

- Checks that a new file appeared by the day and time you set
- Checks that the file isn't empty
- Checks CSV and Excel files for conditions such as required columns (off until you turn it on)
- Checks every 5 minutes with automatic checking on, even with the window closed
- Looks once more after the deadline at a file that passed early. If it is now empty, damaged, or no longer meets your conditions, the result changes to "문제 있음" (Problem) and you get a notification

It only reads your files and never sends them anywhere.

## A good fit

You run AI bots or scheduled jobs on a Windows PC, and their results land as files in the same folder every day or every week.

## Not a good fit

- You only get results as messages or app notifications
- Results only go to Google Sheets or the cloud
- You use a Mac
- Your PC is off when the results are due

## What it can't do

Tested on one PC only (the Windows 11 PC it was made on). It hasn't been tried on others yet.

- It can't tell whether the content is right. "정상" (OK) means the conditions you set were met.
- It doesn't check or notify while the PC is off, asleep, or signed out.
- Notifications may be hidden while Windows is on Do Not Disturb.
- It can't tell whether a chat message, email, or phone notification arrived.
- It reports missing rows or columns only if you turn on the table conditions.
- For PDF, Word, and image files, it checks only that the file exists, isn't empty, and is new.
- By default, a file with exactly the same content as an earlier result doesn't count as new. It does if you turn on "내용이 이전과 같아도 새 파일로 인정" (Accept a new file even if its content is the same) in the rule.
- It tells new files by the time they were last modified. If you edit and save yesterday's file, it counts as a new result.
- Even if you choose an Excel sheet, whether the file is new is decided by the whole workbook. A change in another sheet counts too.
- The look after the deadline happens only if a check runs within 15 minutes of it. If the file is gone or can't be read by then, the result stays "정상" (OK) and the reason says so. A file changed after the deadline doesn't change the result either, because the app can't know what it was like at the deadline.
- Problems found when you click "지금 점검" (Check now) in the window appear only in the list. No Windows notification is sent.
- "AI 봇 오류 문구" (AI bot error text) looks for three strings only: `"$schema"`, `"properties"`, and `PENDING_DELIVERY_NOTICE`. It doesn't find other error messages. If your results always contain a certain word, set it as a required word (필수 단어).
- The first row of a table is taken as the header. If there is a title row above the header, set the minimum rows (최소 행 수) to 2 so that a table with no data is caught. You can't use required columns (필수 열) with such a table.
- It can't check files larger than 50 MB, or Excel files that unpack to more than 1 GB.
- It guesses the naming pattern from the file you pick. Look over the list of matching files before you save.
- It looks only in the folder you pick, not in subfolders.

## What it keeps on your PC

Rules and history are kept in one file on this PC, `%LOCALAPPDATA%\ResultChecker\data.db`, without encryption. The contents of your result files are not kept.

- Rules: their names, folder and file paths, and the conditions you set
- Check history: results and reasons, file names, row counts, words that were found, and file hashes (used to tell whether a file has the same content as an earlier one)
- Activity log: when a rule was made, changed or deleted and what it said then, and errors in checks and notifications
- Settings and times: light or dark mode, the time of the "점검 중" (Checking) notification and the day it was last sent, the time of the last check, when automatic checking was turned on, and the last deadline of each rule that was looked at once more

Deleting a rule leaves the rule and its history in this file. To remove everything, turn off automatic checking, close the window, and delete the `%LOCALAPPDATA%\ResultChecker` folder. The [install guide](INSTALL.md) explains how to remove the app as well.

## Download

[ResultChecker-0.2.0.zip](../../releases/latest) (28.0 MB, about 66 MB unzipped)

On the page that opens, get ResultChecker-0.2.0.zip under Assets. The "Source code" files are not the app.

SHA-256: `7ece5c5e5d6a732a84fb7b1d5bb3099b548d3fedb156fe2c2aea265ebada2008` (to check it, run `Get-FileHash <file>` in PowerShell)

The app isn't code-signed, so Windows shows a warning the first time you run it. On a work PC, ask your IT team first. See the [install guide](INSTALL.md).

## Switching from 0.1.1

1. In the old app, turn off automatic checking and close the window.
2. Unzip the new version into a new folder, not over the old one.
3. Open the new app. Your rules and history are still there.
4. Turn on automatic checking in the new app. Until you do, nothing is checked.

The steps are the same if you come straight from 0.1.0.

## Feedback

Please open an [issue](../../issues), in English or Korean. You need a GitHub account, and anyone can read what you post. Don't include file contents or personal information.

## Build it yourself

You need Windows and Python 3.13. In PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -n auto
.\build.ps1
```

The app is built in `dist-next\결과확인도구`.

## License

The code in this repository is under the [MIT License](LICENSE). The app also uses Qt (PySide6-Essentials, LGPLv3), the Pretendard font (SIL OFL 1.1), and others. Full texts and source locations are in the [`licenses`](licenses) folder.
