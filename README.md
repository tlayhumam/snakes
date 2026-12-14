# SNICKZ — سنيكس

لعبة Snakes عربية، مع جولات تنافسية، روليت، إحالات، تخصيص الثعبان، محفظة ولوحة إدارة. تعمل محلياً برصيد تجريبي افتراضياً، وتدعم محفظة حقيقية عند تفعيل إعدادات الإنتاج.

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

وضع التطوير تجريبي افتراضياً. في وضع الإنتاج تُضاف إيداعات CoinPayments المؤكدة إلى المحفظة، ويُحجز مبلغ السحب قبل تنفيذ التحويل الآلي. راجع دليل الخادم لإعداد مفاتيح الدفع والسحب وإدارة العمليات غير المحسومة.
