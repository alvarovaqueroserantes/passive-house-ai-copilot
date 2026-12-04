"use client";
import { useI18n } from "@/lib/i18n";
import { claimAuthorityLabel, claimLimitExactness, claimProvenance, type PublicationView } from "@/lib/material-publication";

/** Scope first, details on demand. No facts are regenerated in this component. */
export function PublicationStatus({ view }: { view: PublicationView }) {
  const { t } = useI18n();
  if (view.kind === "pending") return null;
  const publication = view.publication;
  return <section aria-label={t("publication.label")} className="mb-3 border-b border-border-subtle pb-3 text-xs text-text-secondary">
    <p className="m-0 font-semibold">{t(`publication.${view.kind}`)}</p>
    {publication && <>
      <p className="mb-1 mt-1">{t("publication.scope")}</p>
      {publication.limitations.map((limitation, i) => <p key={i} className="m-0">{limitation}</p>)}
      <details className="mt-2">
        <summary className="cursor-pointer rounded focus-ring">{t("publication.details")}</summary>
        <p className="my-2">{t("publication.historical")}</p>
        <p className="break-all font-mono">{t("publication.hash")}: {publication.content_hash}</p>
        <ul className="m-0 space-y-2 pl-5">
          {publication.claims.map((claim) => {
            const exactness = claimLimitExactness(claim);
            return <li key={claim.claim_id}>
              <span>{claim.subject.label}</span>{" · "}<span>{claimAuthorityLabel(claim, t)}</span>
              <div className="break-all font-mono">{claim.claim_id}</div>
              <dl className="m-0">
                {exactness && <div className="flex flex-wrap gap-x-1">
                  <dt>{t("publication.limit.exactness")}:</dt><dd className="m-0 break-all font-mono">{exactness}</dd>
                </div>}
                {claimProvenance(claim).map(([key, value]) => <div key={key} className="flex flex-wrap gap-x-1">
                  <dt>{t(`publication.context.${key}`)}:</dt><dd className="m-0 break-all font-mono">{value}</dd>
                </div>)}
              </dl>
              {claim.evidence.map((e) => <div key={e.ref_id} className="break-all font-mono">{e.ref_id}: {e.snapshot_hash}</div>)}
              {claim.derivation && <div>{t("publication.derivation")}: <code className="break-all">{JSON.stringify(claim.derivation)}</code></div>}
              {claim.assumptions.map((assumption, i) => <p key={i} className="m-0">{assumption}</p>)}
            </li>;
          })}
          {publication.unresolved.map((item, i) => <li key={`unresolved-${i}`}>
            {t("publication.unresolved")}: <code>{item.code}</code>
          </li>)}
        </ul>
      </details>
    </>}
  </section>;
}
