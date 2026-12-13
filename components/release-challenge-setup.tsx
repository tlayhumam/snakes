import { ArrowRight, LockKeyhole, Plus, UserRound } from "lucide-react";

export function ReleaseChallengeSetup({ onShowRanking }: { onShowRanking: () => void }) {
  return <section className="rel-celebrity-setup" aria-labelledby="rel-celebrity-setup-title">
    <header className="rel-page-panel rel-celebrity-setup-heading">
      <span className="release-reward-art" data-art="crown" aria-hidden="true" />
      <span className="rel-challenges-soon">قريباً</span>
      <h1 id="rel-celebrity-setup-title">إنشاء تحدي المشاهير</h1>
      <p>تحديات البث المباشر · ٣٠ لاعباً</p>
      <button type="button" className="rel-celebrity-setup-return" onClick={onShowRanking}><ArrowRight />سجل التحديات</button>
    </header>
    <div className="rel-page-panel rel-celebrity-setup-board" dir="ltr">
      <div className="rel-celebrity-setup-config" dir="rtl">
        <section className="rel-celebrity-setup-card rel-celebrity-prize" aria-labelledby="rel-celebrity-prize-title">
          <h2 id="rel-celebrity-prize-title">قيمة الجائزة</h2>
          <div className="rel-celebrity-prize-art"><span className="release-reward-art" data-art="trophy" aria-hidden="true" /><span>—</span></div>
          <p>يحدد المنظّم قيمة الجائزة عند إنشاء التحدي.</p>
        </section>
        <section className="rel-celebrity-setup-card rel-celebrity-invite" aria-labelledby="rel-celebrity-invite-title">
          <h2 id="rel-celebrity-invite-title">إضافة معرّفات اللاعبين</h2>
          <div className="rel-celebrity-invite-preview" dir="ltr">
            <span dir="ltr">SNK-</span><button type="button" disabled><Plus aria-hidden="true" />إضافة</button>
          </div>
        </section>
      </div>
      <section className="rel-celebrity-setup-card rel-celebrity-roster" dir="rtl" aria-labelledby="rel-celebrity-roster-title">
        <h2 id="rel-celebrity-roster-title">قائمة اللاعبين <bdi dir="ltr">(0 / 30)</bdi></h2>
        <div className="rel-celebrity-roster-grid" aria-hidden="true">
          {Array.from({ length: 8 }, (_, position) => <span key={position}><UserRound /><i /></span>)}
        </div>
        <p><LockKeyhole aria-hidden="true" />المشاركة بدعوة خاصة</p>
      </section>
    </div>
    <button className="rel-page-gold rel-celebrity-setup-action" type="button" disabled><LockKeyhole aria-hidden="true" />إنشاء تحدٍّ</button>
  </section>;
}
