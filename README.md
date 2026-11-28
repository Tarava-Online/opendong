<div dir="rtl">

# دونگینو (Open Dong)

<p align="center"><img src="docs/design/dongino-logo.png" alt="لوگوی دونگینو" width="180"></p>

دونگینو اپ متن‌باز اندروید و سروری است که می‌توانید خودتان میزبانی کنید، برای ثبت و تقسیم خرج دورهمی و سفر با دوستان. نام پروژه Open Dong و نام اپ دونگینو است.

**وب‌سایت، دانلود اپ و راهنمای نصب:** [dongino.tarava.online](https://dongino.tarava.online)

## وضعیت

پروژه در حال توسعه و در مرحله آزمایشی است. **محاسبه دونگ هر نفر و پیشنهاد تسویه هنوز ساخته نشده است.**

آنچه در کد هست:

- حساب با شماره تلفن و رمز عبور، و بازیابی رمز با ایمیل تأییدشده
- گروه دوستان و دعوت با کد یا شماره تلفن
- خانوار، افراد تحت تکفل و ضریب سهم (مثلاً بچه‌ها با سهم کمتر)
- دورهمی با تاریخ، مکان، حاضران و مهمان‌ها
- ثبت هزینه به صورت مبلغ کلی یا ریز اقلام، با یک یا چند پرداخت‌کننده و عکس رسید
- گرفتن نسخه‌ای از داده‌ها و حذف حساب

تغییرهای تازه شاخه `main` ممکن است هنوز در آخرین نسخه منتشرشده نباشند.

برنامه بعدی: دفتر حساب گروه، محاسبه دونگ، صندوق، تسویه و اعلان‌ها. شرح کامل در [سند محصول و نقشه راه](docs/epic-plan.md) (انگلیسی) است.

## میزبانی روی سرور خودتان

راهنمای راه‌اندازی با Docker Compose در [`deploy/README.md`](deploy/README.md) است (انگلیسی).

## ساختار مخزن

| مسیر | محتوا |
| --- | --- |
| `app/` | اپ اندروید (Flutter) |
| `server/` | سرور (FastAPI و Postgres با row-level security) |
| `contract/` | فایل `openapi.yaml`، مرجع API |
| `deploy/` | فایل‌های راه‌اندازی سرور |
| `docs/` | سند محصول، تصمیم‌های معماری و مدل تهدید |
| `tool/` | اسکریپت‌های اجرای بررسی‌های CI روی سیستم خودتان |

## مشارکت و امنیت

- [راهنمای مشارکت](CONTRIBUTING.md)
- [آیین‌نامه رفتاری](CODE_OF_CONDUCT.md)
- [گزارش مشکل امنیتی](SECURITY.md): آسیب‌پذیری را در issue عمومی ننویسید.

کد، مستندات فنی و پیام‌های commit به انگلیسی هستند.

## مجوز

Copyright (C) the Open Dong contributors.

این پروژه با مجوز GNU Affero General Public License نسخه ۳ یا بالاتر (AGPL-3.0-or-later) منتشر می‌شود. متن کامل در [LICENSE](LICENSE) است.

</div>

---

## English

Open Dong is an open-source Android app and self-hostable server for splitting the costs of
gatherings and trips with friends. The app is called Dongino. It is in early, pilot-stage
development: groups, events, expenses and receipts exist; per-person shares and settlement are
not built yet. Website (Persian): [dongino.tarava.online](https://dongino.tarava.online).
Self-hosting: [`deploy/README.md`](deploy/README.md). Licence: AGPL-3.0-or-later.
