# SNICKZ — سنيكس

نموذج عربي قابل للعب للعبة Snakes، مع رصيد تجريبي، جولات مدفوعة افتراضياً، روليت، إحالات، تخصيص الثعبان، محفظة ولوحة إدارة.

## التشغيل

شغّل الواجهة وخادم FastAPI وقاعدة MySQL:

```bash
docker compose up --build
```

افتح `http://localhost:3010` للعب و`http://localhost:8010/api/docs` لتوثيق API. تُطبّق ترحيلات قاعدة البيانات تلقائياً قبل تشغيل الخادم.

لتطوير الواجهة مع خدمة API المحلية، شغّل `FRONTEND_ORIGIN=http://localhost:5173 docker compose up --build api`، ثم `NEXT_PUBLIC_API_URL=http://localhost:8010 npm run dev` في نافذة أخرى.

راجع [دليل الخادم](backend/README.md) لإعداد CoinPayments وإدارة بيئة النشر.

## اختبارات التحقق

```bash
npm run build
./node_modules/.bin/tsc --noEmit
cd backend && .venv/bin/python -m pytest
```

أرصدة اللعب والجوائز وطلبات السحب تجريبية. التكامل مع CoinPayments معطّل افتراضياً، وتبقى الإيداعات المؤكدة منفصلة عن أرصدة اللعب.
