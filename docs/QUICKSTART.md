# Quick start / شروع سریع

```bash
V="python scripts/vep.py"
$V doctor                                   # چه چیزی نصب است / what is available
$V list-presets                             # ۵۰ استایل و ۲۰ زیرنویس
$V inspect raw.mp4
$V plan raw.mp4 --transcript subs.srt --preset 5 --caption-style 3 --platform instagram_reels
$V preview timeline.json                    # پیش‌نمایش کم‌حجم
$V render timeline.json --out out/final.mp4 # خروجی + manifest + QA
```

یک استایل تنها / one preset only:
```bash
$V style --style 31 --input raw.mp4 --output out.mp4
$V style --describe 31                      # تنظیمات / settings
$V captions apply out.mp4 subs.srt --style 5 --out captioned.mp4
```

Models (optional): `$V models list`, then `$V models download matte --yes` after agreeing to size and licence.

سوال‌های رایج: صورت درست در کادر نیست → `--set` لازم نیست، `focus_x` بدهید (۰ تا ۱). متن فارسی را همیشه بازبینی کنید. خروجی قبلی حتی با `--overwrite` بازنویسی نمی‌شود؛ نام فایل جدید انتخاب کنید.

### RC4 safe output scope
Use only a trusted project directory you control, not a shared/malicious concurrently mutable directory. The output guard rejects known links/reparse points and detects identity changes during staging. All outputs are immutable, even with --overwrite. Use a new filename. It is not an operating-system sandbox. Trend catalogs are immutable snapshots; adding to an existing catalog requires --out with a NEW path. Maximum 1 MiB, 500 rows, 2048 characters each field. Existing catalog and concurrent results remain untouched; list/validate require a real existing catalog.
### RC6 immutable outputs
Existing outputs are never replaced, including with the deprecated --overwrite flag. The flag is accepted only for CLI compatibility; choose a NEW filename. Use a trusted local directory, not a shared/untrusted writable tree. No sandbox, hostile-directory race guarantee or broad security claim. The public package contains the authorized synthetic launch GIF only; raw test footage, local test logs and internal prompts stay private.
