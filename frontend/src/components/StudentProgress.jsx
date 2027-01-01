import { useEffect, useState } from 'react';
import { Award, CheckCircle2, Crown, Flame, Rocket, Sparkles, TrendingUp, Trophy } from 'lucide-react';
import { api } from '../api';

const ICON_MAP = {
  rocket: Rocket,
  'check-circle': CheckCircle2,
  crown: Crown,
  trophy: Trophy,
  'trending-up': TrendingUp,
  flame: Flame,
  sparkles: Sparkles,
};

export default function StudentProgress({ student }) {
  const [progress, setProgress] = useState(null);
  const [achData, setAchData] = useState({ achievements: [], earned_count: 0, total_count: 0 });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    Promise.all([
      api.getMyProgress().catch(() => null),
      api.getMyAchievements().catch(() => ({ achievements: [], earned_count: 0, total_count: 0 })),
    ])
      .then(([p, a]) => {
        setProgress(p);
        setAchData(a || { achievements: [], earned_count: 0, total_count: 0 });
      })
      .finally(() => setLoading(false));
  }, [student?.id]);

  if (loading) {
    return <div className="card" style={{ padding: 40, textAlign: 'center' }}>Loading your progress & achievements...</div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div
        style={{
          background: '#263B35',
          color: '#F7F5EF',
          border: '1px solid rgba(167,123,80,0.35)',
          borderRadius: 16,
          padding: '28px 32px',
        }}
      >
        <div style={{ fontSize: '0.72rem', fontWeight: 700, color: '#D4B48C', textTransform: 'uppercase', letterSpacing: '0.1em' }}>
          Academic Progress &amp; Honours
        </div>
        <h2 className="ln-serif" style={{ fontSize: '1.78rem', fontWeight: 600, marginTop: 5, color: '#F7F5EF' }}>
          {student ? `${student.name}'s Reading & Exam Record` : 'Your Reading & Exam Record'}
        </h2>
        <p style={{ color: '#E1DDD2', marginTop: 4, fontSize: '0.9rem' }}>
          Real badges, streaks, and mastery statistics computed strictly from your submitted examinations.
        </p>
      </div>

      <div className="stats-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 14 }}>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#68665F' }}>Exams Completed</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#263B35' }}>{progress?.tests_completed || 0}</div>
        </div>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#68665F' }}>Average Score</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#263B35' }}>{progress?.average_percentage || 0}%</div>
        </div>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#68665F' }}>Best Score</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#A77B50' }}>{progress?.best_percentage || 0}%</div>
        </div>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#68665F' }}>Badges Earned</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#A65D45' }}>
            {achData.earned_count || 0} / {achData.total_count || 0}
          </div>
        </div>
      </div>

      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
          <Award size={20} color="#A77B50" />
          <h3 style={{ fontWeight: 800, color: '#263B35' }}>Achievements</h3>
        </div>
        <div className="ln-ach-grid">
          {(achData.achievements || []).map((a) => {
            const Icon = ICON_MAP[a.icon] || Award;
            return (
              <div key={a.code} className={`ln-ach-card ${a.earned ? 'earned' : ''}`} style={{ opacity: a.earned ? 1 : 0.62 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <div style={{ width: 40, height: 40, borderRadius: 12, background: a.earned ? a.color : '#E1DDD2', color: a.earned ? '#fff' : '#68665F', display: 'grid', placeItems: 'center' }}>
                    <Icon size={20} />
                  </div>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: '0.9rem', color: '#263B35' }}>{a.title}</div>
                    <div style={{ fontSize: '0.72rem', fontWeight: 700, color: a.earned ? '#8C663D' : '#8C8980' }}>
                      {a.earned ? 'EARNED' : 'LOCKED'}
                    </div>
                  </div>
                </div>
                <p style={{ fontSize: '0.8rem', color: '#68665F', marginTop: 10 }}>{a.description}</p>
              </div>
            );
          })}
        </div>
      </div>

      <div className="card">
        <h3 style={{ fontWeight: 800, color: '#263B35', marginBottom: 12 }}>Subject Mastery</h3>
        {!progress?.subject_mastery?.length ? (
          <p style={{ color: '#68665F', fontSize: '0.9rem' }}>
            Complete a mock examination to see your real subject-wise mastery breakdown.
          </p>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {progress.subject_mastery.map((m) => (
              <div key={m.subject}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.86rem', fontWeight: 600, marginBottom: 6 }}>
                  <span>{m.subject} ({m.attempts} attempt{m.attempts > 1 ? 's' : ''})</span>
                  <span style={{ color: '#263B35' }}>Avg {m.average_percentage}% • Best {m.best_percentage}%</span>
                </div>
                <div className="ln-progress-track">
                  <div className="ln-progress-fill" style={{ width: `${Math.min(100, m.average_percentage)}%` }} />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
