'use client';

import React from 'react';
import Link from 'next/link';
import { Activity, RefreshCw, Clock, ShieldCheck, AlertTriangle } from 'lucide-react';

import { useAdminHealth } from '@/hooks/useAdminHealth';
import { HealthStatCards } from '@/components/admin/HealthStatCards';
import { ErrorTrendChart } from '@/components/admin/ErrorTrendChart';
import { ErrorTypeBreakdownChart } from '@/components/admin/ErrorTypeBreakdownChart';
import { ErrorLogInspector } from '@/components/admin/ErrorLogInspector';

export default function AdminHealthPage() {
  const {
    data,
    loading,
    error,
    refresh,
    timeRange,
    setTimeRange,
    level,
    setLevel,
    searchQuery,
    setSearchQuery,
  } = useAdminHealth({ autoRefreshMs: 15000 });

  const timeRanges: ('24h' | '7d' | '30d')[] = ['24h', '7d', '30d'];

  return (
    <div className="space-y-6">
      {/* Dashboard Top Navigation Header */}
      <header className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-6 border-b border-slate-800">
        <div>
          <div className="flex items-center space-x-3">
            <div className="p-2.5 rounded-2xl bg-indigo-600/20 text-indigo-400 border border-indigo-500/30">
              <Activity className="w-6 h-6" />
            </div>
            <div>
              <h1 className="text-xl sm:text-2xl font-extrabold tracking-tight text-white flex items-center gap-2">
                시스템 상태 및 에러 모니터
                <span className="text-xs px-2 py-0.5 rounded-md bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 font-medium">
                  로그 모니터링
                </span>
              </h1>
              <p className="text-xs sm:text-sm text-slate-400 mt-0.5">
                실시간 운영 로그, 에러 빈도 분석 및 시스템 진단
              </p>
            </div>
          </div>
        </div>

        {/* Time Range Selector & Tab Navigation */}
        <div className="flex items-center space-x-3 self-start md:self-auto">
          <Link
            href="/admin"
            className="px-3.5 py-1.5 rounded-xl bg-slate-900 border border-slate-800 hover:border-indigo-500/50 text-slate-300 hover:text-white text-xs font-bold transition-all flex items-center gap-1.5"
          >
            📊 관리자 허브
          </Link>
          <Link
            href="/admin/batch"
            className="px-3.5 py-1.5 rounded-xl bg-slate-900 border border-slate-800 hover:border-indigo-500/50 text-indigo-400 hover:text-indigo-300 text-xs font-bold transition-all flex items-center gap-1.5"
          >
            ⚡ 일괄 사전 생성
          </Link>

          {/* Time Range Selector */}
          <div className="flex items-center p-1 bg-slate-900 border border-slate-800 rounded-xl space-x-1">

            <Clock className="w-3.5 h-3.5 text-slate-500 ml-2 mr-1" />
            {timeRanges.map((range) => (
              <button
                key={range}
                onClick={() => setTimeRange(range)}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all ${
                  timeRange === range
                    ? 'bg-indigo-600 text-white shadow-md'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50'
                }`}
              >
                {range}
              </button>
            ))}
          </div>

          {/* Manual Refresh Button */}
          <button
            onClick={refresh}
            disabled={loading}
            className="flex items-center space-x-2 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-bold shadow-lg shadow-indigo-600/20 transition-all disabled:opacity-50 active:scale-95"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>{loading ? '새로고침 중...' : '새로고침'}</span>
          </button>
        </div>
      </header>

      {/* B-2: API 조회 실패 시 운영 환경에서 가짜 목업 대신 명시적 오류 배너 노출 */}
      {error && (
        <div
          role="alert"
          className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-2xl border border-rose-500/40 bg-rose-950/50 px-5 py-4 text-rose-200"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
            <div>
              <p className="text-sm font-bold text-rose-100">시스템 헬스 데이터를 불러오지 못했습니다</p>
              <p className="text-xs text-rose-300 mt-0.5">{error.message}</p>
            </div>
          </div>
          <button
            onClick={refresh}
            disabled={loading}
            className="px-3.5 py-1.5 rounded-xl bg-rose-600 hover:bg-rose-500 text-white text-xs font-bold transition-all self-start sm:self-auto disabled:opacity-50"
          >
            다시 시도
          </button>
        </div>
      )}

      {!data && loading && !error && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-8 text-center text-sm text-slate-400">
          실시간 시스템 헬스 지표를 불러오는 중입니다...
        </div>
      )}

      {/* 1. Summary Health Stat Cards */}
      <section>
        <HealthStatCards summary={data?.summary} />
      </section>

      {/* 2. Visualizations Grid (AreaChart & DonutChart) */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <ErrorTrendChart data={data?.timeSeries} />
        <ErrorTypeBreakdownChart data={data?.categoryBreakdown} />
      </section>

      {/* 3. Interactive Error Log Inspector */}
      <section>
        <ErrorLogInspector
          logs={data?.logs}
          onRefresh={refresh}
          activeLevel={level}
          onLevelChange={setLevel}
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          isLoading={loading}
        />
      </section>

      {/* Footer */}
      <footer className="pt-6 border-t border-slate-800 text-center text-xs text-slate-500 flex flex-col sm:flex-row items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <ShieldCheck className="w-4 h-4 text-emerald-400" />
          <span>Interactive Video Study Guide System — 상태 진단 서브시스템</span>
        </div>
        <div>
          <span>Route: /admin/health</span>
        </div>
      </footer>
    </div>
  );
}
