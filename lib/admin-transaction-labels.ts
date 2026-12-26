export type AdminTransactionLabelInput = {
  source: "deposit" | "withdrawal" | "ledger";
  kind: string;
  status: string;
  mode: "demo" | "live";
  user_id: string | null;
  amount_micros: number;
  bonus_amount_micros?: number;
  balance_type?: "cash" | "bonus" | "mixed";
  method?: string | null;
};

type Description = { title: string; description: string };
export type AdminTransactionDescription = Description & {
  scope: "محفظة اللاعب" | "صندوق اللعبة" | "عملية دفع";
};

const ledgerLabels: Record<string, Description> = {
  round_entry: { title: "خصم رسوم دخول الجولة", description: "خُصمت رسوم المشاركة من محفظة اللاعب عند بدء الجولة." },
  round_cashout: { title: "إضافة أرباح الجولة إلى المحفظة", description: "أُضيفت قيمة النجوم التي جمعها اللاعب بعد إتمام السحب الآمن داخل الجولة." },
  round_winner_payout: { title: "إضافة أرباح الفوز بالجولة", description: "أُضيفت قيمة النجوم التي جمعها الناجي الأخير إلى محفظته." },
  platform_entry_share: { title: "حصة اللعبة من رسوم الدخول", description: "الحصة المسجلة لصندوق اللعبة من رسوم دخول هذه الجولة." },
  round_fund: { title: "عودة النجوم غير المصروفة إلى الصندوق", description: "عاد المتبقي من قيمة نجوم الجولة إلى صندوق اللعبة بعد احتساب الأرباح المدفوعة. وقد يتضمن مبالغ سبق تخصيصها للجوائز." },
  bot_bounty_funding: { title: "تخصيص جوائز اللاعبين الآليين", description: "خصص صندوق اللعبة قيمة نجوم مقعد آلي. تُضاف النجوم إلى محفظة من جمعها إذا أتمّ السحب الآمن أو فاز بالجولة؛ ويعود المتبقي إلى الصندوق." },
  ticket_bounty_funding: { title: "تخصيص جوائز الدخول بتذكرة", description: "خصص صندوق اللعبة قيمة النجوم المرتبطة بدخول لاعب بتذكرة. هذه الحركة لا تضيف مالاً إلى محفظة اللاعب." },
  demo_ticket_bounty_funding: { title: "تخصيص جوائز تذكرة تجريبية", description: "تخصيص قيمة نجوم لدخول بتذكرة في البيئة التجريبية." },
  cash_star_promo_funding: { title: "تمويل نجوم نقدية لدخول برصيد لعب", description: "خصص الصندوق نقداً لجزء الجوائز الناتج عن دخول برصيد لعب؛ تُحصّل هذه النجوم حسب قواعد الجولة." },
  cash_star_bonus_retirement: { title: "تسوية رصيد اللعب المخصص للنجوم", description: "تسجيل استهلاك جزء رصيد اللعب الذي حلّ محلّه تمويل نقدي للنجوم. هذه القيمة ليست إيراداً نقدياً جديداً." },
  coinpayments_deposit: { title: "إضافة إيداع CoinPayments إلى المحفظة", description: "أُضيف مبلغ الدفع المؤكد إلى رصيد اللاعب النقدي." },
  demo_deposit: { title: "إيداع تجريبي إلى المحفظة", description: "إضافة رصيد في البيئة التجريبية وفق سجل العملية." },
  withdrawal_hold: { title: "حجز مبلغ لطلب سحب خارجي", description: "انتقل المبلغ من الرصيد المتاح إلى الرصيد المحجوز لحين حسم طلب السحب." },
  withdrawal_refund: { title: "إرجاع مبلغ السحب إلى المحفظة", description: "أُعيد المبلغ المحجوز إلى رصيد اللاعب المتاح بعد رفض الطلب أو إلغائه." },
  withdrawal_fee: { title: "رسوم السحب الخارجي لصندوق اللعبة", description: "حصة اللعبة من رسوم طلب سحب معتمد، وليست رسوم شبكة العملة." },
  round_void_refund: { title: "إرجاع رصيد بسبب إلغاء الجولة", description: "أُعيدت رسوم الدخول أو قيمة المزايا المدفوعة لجولة تعذّر إكمالها، إلى نوع الرصيد الأصلي." },
  round_void_reconciliation: { title: "تسوية صندوق جولة ملغاة", description: "تعديل حساب الجولة في الصندوق بعد إعادة الخصومات المستحقة للاعبين." },
  arena_power_purchase: { title: "خصم شراء ميزة داخل الجولة", description: "خُصم ثمن ميزة استُخدمت داخل الجولة من رصيد اللاعب." },
  store_purchase: { title: "خصم شراء من المتجر", description: "خُصم ثمن شراء من المتجر من رصيد اللاعب." },
  registration_bonus: { title: "إضافة مكافأة التسجيل", description: "مكافأة إنشاء الحساب وفق قواعد التسجيل السارية وقت العملية ونوع الرصيد الموضح." },
  roulette_reward: { title: "إضافة مكافأة الروليت", description: "أُضيفت مكافأة عجلة الحظ إلى نوع الرصيد الموضح في الحركة." },
  referral_commission: { title: "إضافة عمولة الإحالة للاعب", description: "قُيدت حصة المُحيل في محفظته وفق قواعد الإحالة السارية وقت العملية." },
  referral_commission_cost: { title: "تكلفة عمولة الإحالة على الصندوق", description: "حصة المُحيل المسجلة كتكلفة على صندوق اللعبة." },
  kill_reward: { title: "إضافة مكافأة إقصاء سابقة", description: "مكافأة مباشرة قُيدت في محفظة اللاعب وفق قواعد الإقصاء السابقة." },
  bot_kill_reward: { title: "إضافة مكافأة إقصاء آلي تجريبية", description: "مكافأة مباشرة من النسخة التجريبية السابقة عند إقصاء لاعب آلي." },
  demo_treasury_bot_bounty: { title: "تمويل مكافأة إقصاء آلي تجريبية", description: "قيمة خصصها الصندوق لتغطية مكافأة إقصاء مباشرة في النسخة التجريبية السابقة." },
  survivor_refund: { title: "رد جزء من رسم الدخول سابقاً", description: "أُعيد الجزء المخصص للمكافأة من رسم الدخول وفق قواعد الجولة السابقة." },
  unclaimed_bounty: { title: "قيمة إقصاء سابقة عادت للصندوق", description: "قيمة إقصاء حُوّلت إلى صندوق اللعبة عند غياب لاعب مستحق، وفق القواعد السابقة." },
  round_score_banked: { title: "تسجيل نقاط الجولة", description: "أُضيفت نقاط الجولة إلى سجل اللاعب؛ ليست هذه العملية طلب تحويل خارجي." },
  payment_reversal_review: { title: "بلاغ عكس دفعة يحتاج مراجعة", description: "أبلغ مزود الدفع عن عكس دفعة. البلاغ يحتاج مراجعة ولا يدل وحده على خصم جديد من المحفظة." },
};

function balanceKind(row: AdminTransactionLabelInput) {
  const bonus = row.bonus_amount_micros ?? (row.balance_type === "bonus" ? row.amount_micros : 0);
  const cash = row.amount_micros - bonus;
  return bonus && cash ? "mixed" : bonus ? "bonus" : "cash";
}

const paymentMethods: Record<string, string> = { coinpayments: "CoinPayments", shamcash: "ShamCash", agent: "وكيل" };

function depositDescription(row: AdminTransactionLabelInput): Description {
  const method = paymentMethods[row.method ?? ""];
  const via = method ? " عبر " + method : "";
  if (row.mode === "demo") return {
    title: row.status === "completed" ? "إيداع تجريبي إلى المحفظة" : "طلب إيداع تجريبي",
    description: row.status === "completed" ? "أُضيف المبلغ إلى محفظة اللاعب التجريبية؛ ولا يمثل دفعة حقيقية." : "يعرض المبلغ المطلوب وحالة الإيداع في البيئة التجريبية، ولا يمثل دفعة حقيقية.",
  };
  if (row.status === "completed") return {
    title: "إيداع مؤكد" + via,
    description: "تأكد الدفع وأُضيف المبلغ إلى رصيد اللاعب النقدي.",
  };
  if (row.status === "needs_review") return {
    title: "إيداع يحتاج مراجعة" + via,
    description: "تحتاج حالة الدفع إلى مراجعة؛ قد يرتبط البلاغ بدفعة سبق قيدها. المبلغ المعروض هو مبلغ الطلب.",
  };
  if (row.status === "cancelled" || row.status === "expired" || row.status === "rejected") return {
    title: "طلب إيداع " + ({ cancelled: "ملغى", expired: "منتهي", rejected: "مرفوض" }[row.status]) + via,
    description: "يعرض مبلغ طلب الإيداع الأصلي وحالته، ولا يمثل إضافة جديدة إلى المحفظة.",
  };
  return { title: "طلب إيداع" + via, description: "المبلغ المطلوب ينتظر تأكيد الدفع قبل إضافته إلى المحفظة." };
}

function withdrawalDescription(row: AdminTransactionLabelInput): Description {
  if (row.mode === "demo") return { title: "طلب سحب تجريبي", description: "طلب سحب في البيئة التجريبية؛ يعرض السجل مبلغ الطلب وحالته دون تحويل مالي حقيقي." };
  if (row.status === "approved" || row.status === "completed") return {
    title: "سحب خارجي معتمد",
    description: "طلب سحب اعتمد تنفيذه إلى جهة خارج اللعبة. يعرض المبلغ الأصلي، وتظهر الرسوم ومرجع التنفيذ في التفاصيل.",
  };
  if (row.status === "rejected" || row.status === "cancelled" || row.status === "expired") return {
    title: "طلب سحب خارجي " + ({ rejected: "مرفوض", cancelled: "ملغى", expired: "منتهي" }[row.status]),
    description: "المبلغ المعروض هو مبلغ الطلب الأصلي، وليس خصماً جديداً. يظهر أي إرجاع مسجّل للرصيد في حركة مستقلة.",
  };
  return {
    title: row.status === "needs_review" ? "طلب سحب خارجي يحتاج مراجعة" : "طلب سحب إلى خارج اللعبة",
    description: "طلب تحويل من محفظة اللاعب إلى جهة خارجية. يبقى المبلغ محجوزاً حتى تأكيد النتيجة؛ توضح الحالة مرحلة التنفيذ.",
  };
}

export function describeAdminTransaction(row: AdminTransactionLabelInput): AdminTransactionDescription {
  if (row.source === "deposit") return { ...depositDescription(row), scope: "عملية دفع" };
  if (row.source === "withdrawal") return { ...withdrawalDescription(row), scope: "عملية دفع" };
  const scope = row.user_id === null ? "صندوق اللعبة" : "محفظة اللاعب";
  const balance = balanceKind(row);
  const note = balance === "bonus" ? " القيمة رصيد لعب غير قابل للسحب." : balance === "mixed" ? " الحركة موزعة بين النقد ورصيد اللعب؛ يظهر كل جزء على حدة." : "";
  if (row.kind === "admin_wallet_adjustment") {
    const add = row.amount_micros > 0;
    const title = row.amount_micros === 0 ? "تعديل يدوي للرصيد" : balance === "cash"
      ? add ? "إضافة نقدية يدوية" : "خصم نقدي يدوي"
      : balance === "bonus" ? add ? "إضافة رصيد لعب يدوية" : "خصم يدوي من رصيد اللعب"
        : add ? "إضافة يدوية للنقد ورصيد اللعب" : "خصم يدوي من النقد ورصيد اللعب";
    return { title, description: "عدّل المسؤول رصيد اللاعب مباشرة. يظهر سبب التعديل في التفاصيل." + note, scope };
  }
  const known = Object.hasOwn(ledgerLabels, row.kind) ? ledgerLabels[row.kind] : null;
  return {
    title: known?.title ?? (scope === "صندوق اللعبة" ? "حركة داخلية لصندوق اللعبة" : "حركة في رصيد اللاعب"),
    description: (known?.description ?? "قيد مسجل على الجهة الموضحة. راجع الرمز الداخلي والمرجع في التفاصيل لمعرفة مصدره.") + note,
    scope,
  };
}
