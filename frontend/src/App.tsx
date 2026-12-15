import { lazy } from "react";
import { BrowserRouter, Navigate, Outlet, Route, Routes } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import { queryClient } from "@/lib/queryClient";
import { AuthProvider } from "@/contexts/AuthContext";
import { ToastProvider } from "@/contexts/ToastContext";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { Layout } from "@/components/Layout";
import { LoginPage } from "@/pages/LoginPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { AlertsPage } from "@/pages/AlertsPage";
import { SchedulePage } from "@/pages/SchedulePage";
import { SMTPConfigPage } from "@/pages/SMTPConfigPage";
import { DocumentTaggingConfigPage } from "@/pages/DocumentTaggingConfigPage";
import { UsersPage } from "@/pages/UsersPage";
import { AuditLogsPage } from "@/pages/AuditLogsPage";

const StandardDetailPage = lazy(() => import("@/pages/StandardDetailPage").then(module => ({ default: module.StandardDetailPage })));

const StandardsPage = lazy(() => import("@/pages/StandardsPage").then(module => ({ default: module.StandardsPage })));

const DistributionListsPage = lazy(() => import("@/pages/DistributionListsPage").then(module => ({ default: module.DistributionListsPage })));

const FeedsPage = lazy(() => import("@/pages/FeedsPage").then(module => ({ default: module.FeedsPage })));

// Layout route: ProtectedRoute + Layout together as the parent route element
function ProtectedLayout() {
  return (
    <ProtectedRoute>
      <Layout />
    </ProtectedRoute>
  );
}

// Admin-only layout: re-check admin role inside the layout
function AdminLayout() {
  return (
    <ProtectedRoute requireAdmin>
      <Outlet />
    </ProtectedRoute>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <ToastProvider>
            <Routes>
              {/* Public routes */}
              <Route path="/login" element={<LoginPage />} />
              <Route path="/" element={<Navigate to="/dashboard" replace />} />

              {/* Protected routes — use Layout which renders <Outlet /> for page content */}
              <Route element={<ProtectedLayout />}>
                <Route path="/dashboard" element={<DashboardPage />} />
                <Route path="/alerts" element={<AlertsPage />} />
                <Route path="/standards" element={<StandardsPage />} />
                <Route path="/standards/:id" element={<StandardDetailPage />} />

                {/* Admin-only routes — nested inside ProtectedLayout */}
                <Route element={<AdminLayout />}>
                  <Route path="/feeds" element={<FeedsPage />} />
                  <Route path="/schedule" element={<SchedulePage />} />
                  <Route path="/admin/distribution-lists" element={<DistributionListsPage />} />
                  <Route path="/admin/smtp-config" element={<SMTPConfigPage />} />
                  <Route path="/admin/document-tagging" element={<DocumentTaggingConfigPage />} />
                  <Route path="/users" element={<UsersPage />} />
                  <Route path="/admin/audit-logs" element={<AuditLogsPage />} />
                </Route>
              </Route>

              {/* 404 fallback */}
              <Route path="*" element={<Navigate to="/dashboard" replace />} />
            </Routes>
          </ToastProvider>
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
