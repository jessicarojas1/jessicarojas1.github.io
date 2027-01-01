/** Administration. Each section appears only for people with its permission; the server checks again. */
import type { ReactNode } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { useSession } from "../session";
import { Page } from "../ui";
import { Access } from "./Access";
import { ApiAccess, Certificates, Integrations, Webhooks } from "./AdminConnections";
import { AccessReview, Audit, Classifications, Disposition, Holds, Retention } from "./AdminCompliance";
import { LegalPage } from "./AdminLegal";
import { Emails, Health, Holidays, Policy, Settings, StructurePage } from "./AdminSettings";

type Section = [path: string, label: string, permissions: string[], page: ReactNode];
const GROUPS: [string, Section[]][] = [
  ["People", [["people", "People and permissions", ["user.view", "user.manage", "user.roles"], <Access />], ["structure", "Departments and groups", ["user.structure"], <StructurePage />], ["review", "Access review", ["user.review"], <AccessReview />]]],
  ["Compliance", [["audit", "Audit log", ["compliance.audit_view"], <Audit />], ["classifications", "Classifications", ["compliance.classifications"], <Classifications />], ["retention", "Retention", ["compliance.retention"], <Retention />], ["legal", "Legal and privacy", ["compliance.legal", "compliance.privacy"], <LegalPage />], ["holds", "Legal holds", ["compliance.holds"], <Holds />], ["disposition", "Disposition", ["compliance.dispose"], <Disposition />]]],
  ["Security", [["policy", "Signing rules", ["security.settings"], <Policy />], ["certificates", "Certificates", ["security.certificates"], <Certificates />], ["api", "API access", ["security.api"], <ApiAccess />], ["webhooks", "Webhooks", ["security.api"], <Webhooks />]]],
  ["System", [["settings", "Settings and branding", ["system.settings"], <Settings />], ["emails", "Email texts", ["system.settings"], <Emails />], ["holidays", "Holidays", ["system.settings"], <Holidays />], ["integrations", "Integrations", ["system.integrations"], <Integrations />], ["health", "Health and jobs", ["system.health", "system.jobs"], <Health />]]],
];

export default function Admin() {
  const { can } = useSession();
  const groups = GROUPS.map(([name, list]) => [name, list.filter(([, , p]) => p.some(can))] as const).filter(([, list]) => list.length);
  const sections = groups.flatMap(([, list]) => list);
  if (!sections.length) return <Page title="Administration"><p className="notice">You have no administration permissions.</p></Page>;
  return (
    <div className="admin">
      <nav aria-label="Administration" className="admin-nav">{groups.map(([name, list]) => <div key={name}><h2>{name}</h2>{list.map(([path, label]) => <NavLink key={path} to={`/admin/${path}`}>{label}</NavLink>)}</div>)}</nav>
      <div className="admin-body"><Routes>
        <Route index element={<Navigate to={sections[0]![0]} replace />} />
        {sections.map(([path, label, , page]) => <Route key={path} path={path} element={<Page title={label} crumbs={[["Administration", "/admin"]]}>{page}</Page>} />)}
        <Route path="*" element={<p className="notice">This section does not exist, or you may not open it.</p>} />
      </Routes></div>
    </div>
  );
}
