# Install guide

**English** | [한국어](INSTALL.ko.md)

There is no installer. Unzip the file, keep the folder together, and run the app. The app is in Korean, so button names below are given in Korean with their meaning.

On a work PC, ask your IT team first.

## 1. Unzip

Right-click the downloaded file and choose **Extract All**. Don't run the app from inside the zip file.

## 2. Put the folder somewhere permanent

Move the `결과확인도구` folder to where you want to keep it, such as Documents. `결과확인도구.exe` won't open if you move it on its own. If you move the folder after turning on automatic checking, the checks stop.

## 3. Run it, and the Windows warning

Double-click `결과확인도구.exe`. You may see **Windows protected your PC**, because the app isn't code-signed and few people have downloaded it so far. If you got it from this repository, choose **More info**, then **Run anyway**.

On a PC with **Smart App Control** on, the app may be blocked with no way to run it. This version won't work there. Please don't change your security settings for this app.

## 4. Make your first rule

1. Click **결과 파일 선택** (Choose result file) and pick a file that is created again every day or every week.
2. On **마감 설정** (Deadline), set the days and time, then click **다음** (Next) or **계속 진행** (Continue).
3. On **저장 전 확인** (Review), check the details. If it says this deadline's file already exists, choose which deadline to start from.
4. Click **저장 후 자동 점검 켜기** (Save and turn on automatic checking).

Automatic checks run every 5 minutes. A file that meets the conditions shows as "정상" (OK) at the next check and is looked at once more at the first check after the deadline. If the file doesn't meet the conditions, or is missing and nothing showed as "정상" before the deadline, you are notified at the first check after the deadline. If it is still being saved then, the app keeps looking until 10 minutes after the deadline. Turning on automatic checking adds "결과 확인 도구" to the Start menu and a task to Windows Task Scheduler. It doesn't need administrator rights.

Every day at 18:00 you get a "점검 중" (Checking) notification. If it doesn't come, open the app and look.

## 5. Switch from 0.1.1

1. Open the old app, turn off automatic checking with the switch at the top right, and close the window.
2. Unzip the new version into a new folder, not over the old one.
3. Open `결과확인도구.exe` in the new folder. Your rules and history are still there.
4. Turn on automatic checking with the switch at the bottom left. Until you do, nothing is checked.

The steps are the same if you come straight from 0.1.0. Delete the old folder once you have seen the new app check. Keep the `%LOCALAPPDATA%\ResultChecker` folder: your rules and history are in it.

## 6. Remove it

1. Turn off automatic checking with the switch at the bottom left. This removes the scheduled task and the Start menu shortcut.
2. Close the app and delete the `결과확인도구` folder, along with the `licenses` folder, the text file, and the zip that came with it.
3. To remove your rules and history too, delete the `%LOCALAPPDATA%\ResultChecker` folder.

If you deleted the folder first, open Task Scheduler and delete "결과 확인 도구 자동 점검", then delete the "결과 확인 도구" shortcut from the Start menu.
