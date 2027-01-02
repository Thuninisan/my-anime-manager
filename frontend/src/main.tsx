import AuthGate from '@/components/layout/AuthGate';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter, Navigate, RouterProvider } from 'react-router-dom';
import AppLayout from '@/components/layout/AppLayout';
import CachedPages from '@/components/layout/CachedPages';
import './App.css';

const router = createBrowserRouter([
  {
    path: '/',
    element: <AppLayout />,
    children: [
      { index: true, element: <Navigate to="/rss" replace /> },
      { path: '*', element: <CachedPages /> },
    ],
  },
]);

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AuthGate><RouterProvider router={router} /></AuthGate>
  </StrictMode>,
);
