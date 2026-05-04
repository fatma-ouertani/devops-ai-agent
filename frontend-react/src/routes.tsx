import { createBrowserRouter, Navigate } from 'react-router-dom';
import { Layout } from '@/components/layout/Layout';
import { ProtectedRoute } from '@/auth/ProtectedRoute';
import { Login } from '@/pages/Login';
import { VaultSetup } from '@/pages/VaultSetup';
import { Chat } from '@/pages/Chat';
import { Memory } from '@/pages/Memory';
import { Report } from '@/pages/Report';
import { Architecture } from '@/pages/Architecture';

export const router = createBrowserRouter([
  {
    path: '/login',
    element: <Login />,
  },
  {
    path: '/',
    element: (
      <ProtectedRoute>
        <Layout />
      </ProtectedRoute>
    ),
    children: [
      { index: true, element: <Navigate to="/chat" replace /> },
      { path: 'vault-setup', element: <VaultSetup /> },
      { path: 'chat', element: <Chat /> },
      { path: 'memory', element: <Memory /> },
      { path: 'report', element: <Report /> },
      { path: 'architecture', element: <Architecture /> },
    ],
  },
  {
    path: '*',
    element: <Navigate to="/chat" replace />,
  },
]);
