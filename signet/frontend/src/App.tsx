import { Component, Suspense, lazy } from "react";
import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ChangePassword, ChoosePassword, SignIn } from "./pages/SignIn";
import { RequiredSetup } from "./pages/TwoStep";
import { Dashboard } from "./pages/Dashboard";
import { Documents } from "./pages/Documents";
import { Notifications, Tasks } from "./pages/Tasks";
import { Shell } from "./Shell";
import { useSession } from "./session";
import { Empty, Page, message } from "./ui";

const DocumentPage = lazy(() => import("./pages/Document"));
const PreparePage = lazy(() => import("./pages/Prepare"));
const Workflows = lazy(() => import("./pages/Workflows").then((m) => ({ default: m.Workflows })));
const BuilderPage = lazy(() => import("./pages/Builder"));
const Templates = lazy(() => import("./pages/Templates").then((m) => ({ default: m.Templates })));
const TemplatePage = lazy(() => import("./pages/Templates").then((m) => ({ default: m.TemplatePage })));
const Reports = lazy(() => import("./pages/Reports").then((m) => ({ default: m.Reports })));
const Profile = lazy(() => import("./pages/Profile").then((m) => ({ default: m.Profile })));
const Admin = lazy(() => import("./pages/Admin"));
const VerifyFile = lazy(() => import("./pages/Verify").then((m) => ({ default: m.VerifyFile })));
const PublicVerify = lazy(() => import("./pages/Verify").then((m) => ({ default: m.PublicVerify })));
const OpenLink = lazy(() => import("./pages/Sign").then((m) => ({ default: m.OpenLink })));
const SignTask = lazy(() => import("./pages/Sign").then((m) => ({ default: m.SignTask })));

/** A failure while drawing shows a way out instead of an empty page. */
class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  override state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  override render() {
    if (!this.state.failed) return this.props.children;
    return <div className="center"><Empty title="This page stopped working"><button className="btn" onClick={() => window.location.reload()}>Reload the page</button></Empty></div>;
  }
}

function Private() {
  const { me, ready, problem, left } = useSession();
  const at = useLocation();
  if (!ready) return <div className="center" role="status">Loading…</div>;
  if (problem && !me) return <div className="center"><Empty title={message(problem)}><button className="btn" onClick={() => window.location.reload()}>Try again</button></Empty></div>;
  if (!me) return <Navigate to="/login" replace state={left ? null : { from: at.pathname + at.search }} />;
  if (me.must_change_password) return <ChangePassword />;
  if (me.mfa.setup_required) return <RequiredSetup />;
  return (
    <Shell>
      <Boundary key={at.pathname.startsWith("/admin") ? "admin" : at.pathname}>
        <Suspense fallback={<div className="skeletons"><div className="skeleton" /><div className="skeleton" /></div>}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/tasks" element={<Tasks />} />
            <Route path="/inbox" element={<Notifications />} />
            <Route path="/documents" element={<Documents />} />
            <Route path="/documents/:id" element={<DocumentPage />} />
            <Route path="/documents/:id/prepare" element={<PreparePage />} />
            <Route path="/workflows" element={<Workflows />} />
            <Route path="/workflows/:id" element={<BuilderPage />} />
            <Route path="/templates" element={<Templates />} />
            <Route path="/templates/:id" element={<TemplatePage />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/profile" element={<Profile />} />
            <Route path="/verify" element={<VerifyFile />} />
            <Route path="/admin/*" element={<Admin />} />
            <Route path="*" element={<Page title="Page not found"><Empty title="There is nothing at this address" /></Page>} />
          </Routes>
        </Suspense>
      </Boundary>
    </Shell>
  );
}

export function App() {
  return (
    <Boundary>
      <Suspense fallback={<div className="center" role="status">Loading…</div>}>
        <Routes>
          <Route path="/login" element={<SignIn />} />
          <Route path="/password" element={<ChoosePassword />} />
          <Route path="/s" element={<OpenLink />} />
          <Route path="/check" element={<PublicVerify />} />
          <Route path="/verify/:code" element={<PublicVerify />} />
          <Route path="/sign/:id" element={<SignTask />} />
          <Route path="*" element={<Private />} />
        </Routes>
      </Suspense>
    </Boundary>
  );
}
