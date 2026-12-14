const payoutErrorMessages: Record<string, string> = {
  automation_disabled: "تم إيقاف السحب مؤقتاً قبل إرسال التحويل.",
  quote_expired: "انتهت صلاحية عرض التحويل قبل تنفيذه. يمكنك طلب عرض جديد.",
  treasury_unavailable: "خدمة التحويل غير متاحة حاليًا. يرجى المحاولة لاحقًا.",
  quote_changed: "تغيّرت رسوم الشبكة. يلزم طلب عرض تحويل جديد.",
  submission_uncertain: "جارٍ التحقق من وصول الطلب إلى جهة التحويل. لا تُعد إرسال الطلب.",
  confirmation_required: "بانتظار استكمال تأكيد التحويل لدى CoinPayments.",
  provider_reference_mismatch: "تتحقق الإدارة من مرجع التحويل قبل اعتماد النتيجة.",
  provider_amount_mismatch: "تتحقق الإدارة من مبلغ التحويل قبل اعتماد النتيجة.",
  provider_destination_mismatch: "تتحقق الإدارة من وجهة التحويل قبل اعتماد النتيجة.",
  provider_cancelled: "ألغت جهة التحويل العملية.",
  permission_denied: "خدمة التحويل غير متاحة حاليًا. يرجى المحاولة لاحقًا.",
  insufficient_provider_balance: "لا تتوفر سيولة كافية لدى جهة التحويل حاليًا.",
  below_provider_minimum: "المبلغ أقل من الحد الأدنى المسموح به لهذه العملة.",
  invalid_destination: "عنوان المحفظة أو وسم الوجهة غير مقبول لدى جهة التحويل.",
  authentication_failed: "خدمة التحويل غير متاحة حاليًا. يرجى المحاولة لاحقًا.",
  provider_rejected: "لم تقبل جهة التحويل الطلب.",
};

export function payoutErrorMessage(code: string) {
  return payoutErrorMessages[code] ?? "تحتاج حالة التحويل إلى التحقق من فريق الدعم.";
}
