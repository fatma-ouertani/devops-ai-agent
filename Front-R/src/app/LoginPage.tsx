import { useState } from 'react';
import type { LoginConfig } from '../App';

// Même convention que le reste de l'app (DirectionC_Complete.tsx)
const API_BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8765';

interface Props {
  onLogin: (config: LoginConfig) => void;
}

// ─── Design tokens (Material 3 — blue) ──────────────────────────────────────────

const T = {
  primary: '#0058be',
  primaryHover: '#0a63cc',
  primaryContainer: '#2170e4',
  onPrimary: '#ffffff',
  onSurface: '#191c1e',
  onSurfaceVariant: '#424754',
  outline: '#727785',
  outlineVariant: '#c2c6d6',
  inputBg: '#ffffff',
  surface: '#f7f9fb',
  surfaceLow: '#f2f4f6',
  error: '#ba1a1a',
  errorContainer: '#ffdad6',
  onErrorContainer: '#93000a',
};

// Background photo from the reference design (gradient fallback if it fails to load).
const IMG_BG =
  "url('https://lh3.googleusercontent.com/aida-public/AB6AXuCXNI89oWpK4X58nfHPR1SoLor3F33-JzNnQTxotLVFxX4wMEXJuncjAmnUIdyCfB51P7pSst_KxSmFrNdPjfhP9Nijijq3mj1auR7RG7ptxqW6EIJfUj4ROUa-Zs1T5ycflP1qjEtXtLflEYt6ruaAHz95lenc0D6ObkJu7IlhNdUHL5hTVhysZLMXGEP7_rsy9r5LTM2bH2sTgBYTLZ61oIPQPNbBpl_BantLA3mYsRKG2jA8yF9C1ca3YtS4XP2BABCnRDDJPu8')";

// ─── Icons (inline SVG — no external font needed) ───────────────────────────────

const IconUser = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" /><circle cx="12" cy="7" r="4" />
  </svg>
);
const IconLock = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="3" y="11" width="18" height="11" rx="2" /><path d="M7 11V7a5 5 0 0 1 10 0v4" />
  </svg>
);
const IconLogin = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4" /><polyline points="10 17 15 12 10 7" /><line x1="15" y1="12" x2="3" y2="12" />
  </svg>
);
const IconLink = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" /><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
  </svg>
);

// ─── Design-system primitives ───────────────────────────────────────────────────

const LCard = ({ children }: { children: React.ReactNode }) => {
  // ⚠️ Plus aucun effet 3D ici : la parallaxe (perspective + rotateX/rotateY +
  // translateZ + onMouseMove) décalait la zone de hit-test → tous les boutons et
  // champs de la carte devenaient inaccessibles. On garde uniquement le visuel
  // (verre clair, halo, ombres) — 100 % cliquable.
  return (
    <div style={{ width: '100%', maxWidth: 440, position: 'relative' as const, zIndex: 10 }}>
      {/* Halo de profondeur derrière la carte (statique) */}
      <div style={{
        position: 'absolute' as const, inset: -2, borderRadius: 24, zIndex: -1,
        background: `linear-gradient(135deg, ${T.primaryContainer}55, transparent 45%, ${T.primary}40)`,
        filter: 'blur(20px)', opacity: 0.6,
      }} />
      <div
        style={{
          position: 'relative' as const, boxSizing: 'border-box' as const, width: '100%',
          background: 'rgba(255, 255, 255, 0.9)',
          backdropFilter: 'blur(16px)', WebkitBackdropFilter: 'blur(16px)',
          border: '1px solid rgba(255, 255, 255, 0.6)', borderRadius: 20, padding: 32,
          boxShadow: [
            '0 1px 0 rgba(255,255,255,0.65) inset',           // liseré lumineux haut
            '0 -1px 0 rgba(16,24,40,0.04) inset',             // ombre interne bas
            '0 2px 6px rgba(16,24,40,0.06)',                  // contact
            '0 18px 30px -12px rgba(16,24,40,0.22)',          // ombre moyenne
            '0 40px 70px -24px rgba(0,88,190,0.30)',          // ombre profonde teintée
          ].join(', '),
        }}
      >
        {children}
      </div>
    </div>
  );
};

const LInput = ({ label, value, onChange, type = 'text', placeholder, icon }: {
  label: string; value: string; onChange: (v: string) => void; type?: string; placeholder?: string; icon?: React.ReactNode;
}) => {
  const [focused, setFocused] = useState(false);
  return (
    <div style={{ marginBottom: 16 }}>
      <label style={{ display: 'block', fontSize: 12, fontWeight: 600, color: T.onSurfaceVariant, marginBottom: 6, textTransform: 'uppercase' as const, letterSpacing: '0.05em' }}>
        {label}
      </label>
      <div style={{ position: 'relative' as const }}>
        {icon && (
          <span style={{ position: 'absolute' as const, left: 12, top: '50%', transform: 'translateY(-50%)', display: 'flex', color: focused ? T.primary : T.outline, transition: 'color 0.15s', pointerEvents: 'none' as const }}>
            {icon}
          </span>
        )}
        <input
          type={type}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          style={{
            width: '100%', boxSizing: 'border-box' as const,
            padding: icon ? '12px 14px 12px 40px' : '12px 14px',
            border: `1px solid ${focused ? T.primary : T.outlineVariant}`, borderRadius: 8,
            fontSize: 15, color: T.onSurface, background: T.inputBg, outline: 'none', fontFamily: 'inherit',
            boxShadow: focused ? `0 0 0 3px ${T.primary}1a` : 'none',
            transition: 'border-color 0.15s, box-shadow 0.15s',
          }}
        />
      </div>
    </div>
  );
};

type LBtnVariant = 'primary' | 'outline';
const LBtn = ({ variant = 'primary', children, onClick, disabled, type = 'button', style }: {
  variant?: LBtnVariant; children: React.ReactNode; onClick?: () => void; disabled?: boolean; type?: 'button' | 'submit'; style?: React.CSSProperties;
}) => {
  const [hover, setHover] = useState(false);
  const [pressed, setPressed] = useState(false);
  const lift = !disabled && hover && !pressed; // léger soulèvement au survol
  const base: Record<LBtnVariant, React.CSSProperties> = {
    primary: {
      background: disabled ? '#9bbfe8' : hover ? T.primaryHover : T.primary,
      color: T.onPrimary, border: '1px solid transparent',
      boxShadow: disabled
        ? 'none'
        : pressed
          ? '0 1px 2px rgba(0,88,190,0.35), 0 1px 0 rgba(255,255,255,0.25) inset'
          : `0 1px 0 rgba(255,255,255,0.30) inset, 0 ${lift ? 8 : 4}px ${lift ? 18 : 10}px -2px rgba(0,88,190,0.45)`,
    },
    outline: {
      background: hover && !disabled ? T.surfaceLow : '#ffffff',
      color: T.onSurface, border: `1px solid ${T.outlineVariant}`,
      boxShadow: pressed ? 'none' : lift ? '0 6px 14px -4px rgba(16,24,40,0.18)' : '0 1px 2px rgba(16,24,40,0.06)',
    },
  };
  return (
    <button
      type={type} onClick={onClick} disabled={disabled}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => { setHover(false); setPressed(false); }}
      onMouseDown={() => setPressed(true)}
      onMouseUp={() => setPressed(false)}
      style={{
        ...base[variant], height: 44, padding: '0 16px', borderRadius: 8, fontSize: 14, fontWeight: 600,
        cursor: disabled ? 'not-allowed' : 'pointer', fontFamily: 'inherit',
        display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 8,
        transform: disabled ? 'none' : pressed ? 'translateY(1px) scale(0.985)' : lift ? 'translateY(-1px)' : 'translateY(0)',
        transition: 'background 0.15s, box-shadow 0.15s, transform 0.1s',
        ...style,
      }}
    >
      {children}
    </button>
  );
};

// ─── Role display ───────────────────────────────────────────────────────────────

const ROLE_DISPLAY: Record<string, { icon: string; color: string; bg: string; border: string; desc: string }> = {
  admin:     { icon: '👑', color: '#059669', bg: '#ecfdf5', border: '#6ee7b7', desc: 'Accès complet + gestion des utilisateurs' },
  ops:       { icon: '⚙️', color: '#d97706', bg: '#fffbeb', border: '#fcd34d', desc: 'Infrastructure + déploiement + secrets' },
  developer: { icon: '💻', color: '#4f46e5', bg: '#eef2ff', border: '#c7d2fe', desc: 'Déploiements + CI/CD + pipelines' },
  viewer:    { icon: '👁️', color: '#374151', bg: '#f3f4f6', border: '#e5e7eb', desc: 'Lecture seule — monitoring et historique' },
};

export default function LoginPage({ onLogin }: Props) {
  const [deployMode, setDeployMode] = useState<'single' | 'manifest'>('single');
  const [repoUrl, setRepoUrl] = useState('https://github.com/wsvincent/lithium');
  const [environment, setEnvironment] = useState<'staging' | 'production'>('staging');
  const [manifestFile, setManifestFile] = useState<File | null>(null);
  const [manifestAppName, setManifestAppName] = useState('');
  const [dragOver, setDragOver] = useState(false);

  // Auth
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState('');
  const [authUser, setAuthUser] = useState<{ username: string; role: string; token: string } | null>(null);

  const handleManifestFile = async (file: File) => {
    setManifestFile(file);
    const text = await file.text();
    const match = text.match(/\*\*Nom\*\*\s*:\s*(.+)/);
    if (match) { setManifestAppName(match[1].trim().replace(/`/g, '')); }
    else { setManifestAppName(file.name.replace('.md', '')); }
  };

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password.trim()) return;
    setAuthLoading(true);
    setAuthError('');
    try {
      const resp = await fetch(`${API_BASE}/api/v1/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username.trim(), password }),
      });
      const data = await resp.json();
      if (resp.ok && data.access_token) {
        setAuthUser({ username: data.user.username, role: data.user.role, token: data.access_token });
        setAuthError('');
      } else {
        setAuthError(data.detail || 'Identifiants incorrects');
      }
    } catch {
      setAuthError('Impossible de contacter le serveur');
    } finally {
      setAuthLoading(false);
    }
  };

  const canContinue = () => {
    if (!authUser) return false;
    if (deployMode === 'single') return repoUrl.trim().length > 0;
    if (deployMode === 'manifest') return manifestFile !== null;
    return false;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canContinue() || !authUser) return;
    let manifestContent = '';
    if (manifestFile) manifestContent = await manifestFile.text();
    onLogin({
      repoUrl: deployMode === 'manifest' ? '' : repoUrl,
      environment,
      token: authUser.token,
      deployMode,
      manifestContent: manifestContent || undefined,
      manifestAppName: manifestAppName || undefined,
    });
  };

  const modes = [
    { id: 'single' as const, icon: '🔗', label: 'GitHub' },
    { id: 'manifest' as const, icon: '📄', label: 'Manifest' },
  ];

  const roleInfo = authUser ? ROLE_DISPLAY[authUser.role] : null;

  const dividerLabel = (text: string) => (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, margin: '4px 0 16px' }}>
      <div style={{ flex: 1, height: 1, background: T.outlineVariant }} />
      <span style={{ fontSize: 11, color: T.onSurfaceVariant, fontWeight: 600, whiteSpace: 'nowrap' as const, textTransform: 'uppercase' as const, letterSpacing: '0.08em' }}>{text}</span>
      <div style={{ flex: 1, height: 1, background: T.outlineVariant }} />
    </div>
  );

  const fieldLabel = (text: string) => (
    <label style={{ display: 'block', fontSize: 12, fontWeight: 600, color: T.onSurfaceVariant, marginBottom: 6, textTransform: 'uppercase' as const, letterSpacing: '0.05em' }}>
      {text}
    </label>
  );

  return (
    <div style={{
      flex: 1, minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center',
      position: 'relative' as const, overflowY: 'auto' as const,
      padding: '64px 24px', fontFamily: 'Inter, system-ui, sans-serif',
      backgroundColor: '#e9eef5',
      backgroundImage: `linear-gradient(135deg, rgba(0,88,190,0.14) 0%, rgba(0,88,190,0.02) 55%, rgba(146,71,0,0.06) 100%), ${IMG_BG}`,
      backgroundSize: 'cover', backgroundPosition: 'center', backgroundRepeat: 'no-repeat', backgroundAttachment: 'fixed',
    }}>
      <LCard>

        {/* Header */}
        <div style={{ display: 'flex', flexDirection: 'column' as const, alignItems: 'center', marginBottom: 28 }}>
          <div style={{
            position: 'relative' as const, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 64, height: 64,
            background: `linear-gradient(160deg, ${T.primaryContainer}, ${T.primary})`, borderRadius: 16,
            marginBottom: 14,
            boxShadow: '0 1px 0 rgba(255,255,255,0.5) inset, 0 -6px 12px rgba(0,0,0,0.18) inset, 0 14px 28px -6px rgba(0,88,190,0.55)',
          }}>
            <svg width="36" height="36" viewBox="0 0 32 32" fill="none" style={{ filter: 'drop-shadow(0 2px 3px rgba(0,0,0,0.28))' }}>
              <path d="M6 17 L16 7.5 L26 17" stroke="#fff" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M6 24.5 L16 15 L26 24.5" stroke="#fff" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" strokeOpacity="0.55" />
            </svg>
            <div style={{ position: 'absolute' as const, top: 0, left: 0, right: 0, height: '45%', borderRadius: '16px 16px 36px 36px', background: 'linear-gradient(to bottom, rgba(255,255,255,0.35), transparent)', pointerEvents: 'none' as const }} />
          </div>
          <h1 style={{ fontSize: 26, fontWeight: 800, color: T.onSurface, letterSpacing: '-0.025em', margin: 0 }}>Aiden</h1>
          <p style={{ fontSize: 13, color: T.onSurfaceVariant, margin: '6px 0 0', textAlign: 'center' as const }}>
            The Autonomous DevOps Agent
          </p>
        </div>

        {/* ÉTAPE 1 — Authentification */}
        {!authUser ? (
          <form onSubmit={handleLogin}>
            <div style={{ marginBottom: 20, textAlign: 'center' as const }}>
              <div style={{ fontSize: 18, fontWeight: 700, color: T.onSurface, marginBottom: 4 }}>Connexion à votre compte</div>
              <div style={{ fontSize: 13, color: T.onSurfaceVariant }}>Plateforme d'infrastructure pour les équipes modernes</div>
            </div>

            <LInput label="Nom d'utilisateur" value={username} onChange={setUsername} placeholder="admin, ops, developer, viewer" icon={<IconUser />} />
            <LInput label="Mot de passe" value={password} onChange={setPassword} type="password" placeholder="••••••••" icon={<IconLock />} />

            {authError && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 12px', background: T.errorContainer, border: `1px solid ${T.error}33`, borderRadius: 8, fontSize: 13, color: T.onErrorContainer, marginBottom: 14 }}>
                <span style={{ fontSize: 15 }}>⚠️</span>{authError}
              </div>
            )}

            <LBtn type="submit" variant="primary" disabled={authLoading || !username.trim() || !password.trim()} style={{ width: '100%' }}>
              {authLoading ? 'Connexion en cours…' : <>Se connecter <IconLogin /></>}
            </LBtn>
          </form>

        ) : (

          /* ÉTAPE 2 — Déploiement */
          <form onSubmit={handleSubmit}>

            {/* Badge rôle */}
            {roleInfo && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '10px 12px', background: roleInfo.bg, border: `1px solid ${roleInfo.border}`, borderRadius: 10, marginBottom: 20 }}>
                <span style={{ fontSize: 18 }}>{roleInfo.icon}</span>
                <div style={{ flex: 1 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontSize: 13, fontWeight: 700, color: roleInfo.color }}>{authUser.username}</span>
                    <span style={{ fontSize: 10, padding: '1px 6px', borderRadius: 99, background: roleInfo.color + '15', color: roleInfo.color, fontWeight: 700, textTransform: 'uppercase' as const, letterSpacing: '0.04em', border: `1px solid ${roleInfo.border}` }}>{authUser.role}</span>
                  </div>
                  <div style={{ fontSize: 11, color: '#6b7280', marginTop: 2 }}>{roleInfo.desc}</div>
                </div>
                <button type="button" onClick={() => { setAuthUser(null); setUsername(''); setPassword(''); }}
                  style={{ background: 'none', border: 'none', cursor: 'pointer', fontSize: 14, color: '#9ca3af', padding: '2px 6px' }}>✕</button>
              </div>
            )}

            {/* Séparateur */}
            {dividerLabel('Configuration du déploiement')}

            {/* Mode déploiement */}
            <div style={{ marginBottom: 16 }}>
              {fieldLabel('Mode de déploiement')}
              <div style={{ display: 'flex', gap: 8 }}>
                {modes.map((mode) => (
                  <LBtn key={mode.id} variant={deployMode === mode.id ? 'primary' : 'outline'}
                    onClick={() => setDeployMode(mode.id)} style={{ flex: 1, height: 40 }}>
                    {mode.icon} {mode.label}
                  </LBtn>
                ))}
              </div>
            </div>

            {deployMode === 'single' && (
              <LInput label="GitHub repository URL" value={repoUrl} onChange={setRepoUrl} placeholder="https://github.com/org/repo" icon={<IconLink />} />
            )}

            {deployMode === 'manifest' && (
              <div style={{ marginBottom: 16 }}>
                {fieldLabel('Fichier aida-manifest.md')}
                <div
                  onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                  onDragLeave={() => setDragOver(false)}
                  onDrop={(e) => { e.preventDefault(); setDragOver(false); const f = e.dataTransfer.files[0]; if (f) handleManifestFile(f); }}
                  onClick={() => document.getElementById('manifest-input')?.click()}
                  style={{
                    border: `2px dashed ${dragOver ? T.primary : manifestFile ? '#10b981' : T.outlineVariant}`,
                    borderRadius: 10, padding: '20px 16px', cursor: 'pointer',
                    background: dragOver ? '#e8f0fd' : manifestFile ? '#ecfdf5' : T.surface,
                    textAlign: 'center' as const, transition: 'all 0.15s',
                  }}
                >
                  <input id="manifest-input" type="file" accept=".md,.txt" style={{ display: 'none' }}
                    onChange={(e) => { const f = e.target.files?.[0]; if (f) handleManifestFile(f); }} />
                  {manifestFile ? (
                    <>
                      <div style={{ fontSize: 20, marginBottom: 4 }}>✅</div>
                      <div style={{ fontSize: 12, fontWeight: 700, color: '#059669' }}>{manifestAppName || manifestFile.name}</div>
                    </>
                  ) : (
                    <>
                      <div style={{ fontSize: 20, marginBottom: 4 }}>📄</div>
                      <div style={{ fontSize: 12, color: T.onSurfaceVariant }}>Glissez votre aida-manifest.md</div>
                      <div style={{ fontSize: 11, color: '#9ca3af', marginTop: 2 }}>ou cliquez pour sélectionner</div>
                    </>
                  )}
                </div>
                <a href={`${API_BASE}/api/v1/manifest/template`}
                  style={{ fontSize: 11, color: T.primary, display: 'block', marginTop: 6, textAlign: 'right' as const, fontWeight: 600 }}
                  download="aida-manifest.md">
                  ↓ Télécharger le template
                </a>
              </div>
            )}

            {/* Environment */}
            <div style={{ marginBottom: 20 }}>
              {fieldLabel('Environnement')}
              <div style={{ display: 'flex', gap: 8 }}>
                {(['staging', 'production'] as const).map((env) => (
                  <LBtn key={env} variant={environment === env ? 'primary' : 'outline'}
                    onClick={() => setEnvironment(env)} style={{ flex: 1, height: 40 }}>
                    {env}
                  </LBtn>
                ))}
              </div>
            </div>

            <LBtn type="submit" variant="primary" disabled={!canContinue()} style={{ width: '100%' }}>
              🚀 Lancer Aiden
            </LBtn>

          </form>
        )}

      </LCard>

      <p style={{ position: 'absolute' as const, bottom: 16, left: 0, right: 0, textAlign: 'center' as const, fontSize: 11, color: T.onSurfaceVariant, margin: 0 }}>
        ESPRIT PFE 2026 · Ofatma Ouertani
      </p>
    </div>
  );
}
