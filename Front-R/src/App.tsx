import { useState } from 'react';
import LoginPage from './app/LoginPage';
import DirectionC from './app/DirectionC_Complete';

export interface LoginConfig {
  repoUrl: string;
  environment: 'staging' | 'production';
  token?: string;
  deployMode?: 'single' | 'manifest';
  manifestContent?: string;
  manifestAppName?: string;
}

export default function App() {
  const [config, setConfig] = useState<LoginConfig | null>(null);

  if (!config) {
    return (
      <div style={{ minHeight: '100vh', display: 'flex', flexDirection: 'column' }}>
        <LoginPage onLogin={setConfig} />
      </div>
    );
  }

  return <DirectionC config={config} />;
}
