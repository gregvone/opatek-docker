import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import '@fontsource/manrope/400.css';
import '@fontsource/manrope/600.css';
import './styles.css';
import './workspace-theme.css';
import './features/dashboard-visual.css';
import './features/workflows.css';
import './graphic-overhaul.css';

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>);
