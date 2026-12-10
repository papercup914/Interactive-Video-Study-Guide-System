"use client";

import React, { useState, useEffect } from "react";
import { useTask } from "@/app/contexts/TaskContext";
import {
  Loader2,
  CheckCircle2,
  XCircle,
  ChevronUp,
  ChevronDown,
  ExternalLink,
  X,
  Clock,
  FileAudio,
  ListTree,
  BookOpenCheck,
  BookmarkCheck,
  Sparkles
} from "lucide-react";
import { useRouter, usePathname } from "next/navigation";

function formatTime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
}

function formatDurationKorean(seconds: number): string {
  if (!seconds || seconds <= 0) return "방금 전";
  if (seconds < 60) return `${seconds}초`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return s > 0 ? `${m}분 ${s}초` : `${m}분`;
}

const STEPS = [
  { index: 1, title: "자막 및 음성 추출", icon: FileAudio },
  { index: 2, title: "목차 및 학습 개요 설계", icon: ListTree },
  { index: 3, title: "챕터별 맞춤형 가이드 작성", icon: BookOpenCheck },
  { index: 4, title: "최종 검증 및 학습 서재 등록", icon: BookmarkCheck },
];

export function TaskWidget() {
  const {
    status,
    progressText,
    progressDetail,
    elapsedSeconds,
    generationTimeSec,
    errorMessage,
    isGenerating,
    jobId,
    clearTask,
    cancelTask
  } = useTask();

  const [expanded, setExpanded] = useState(false);
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (status === "completed" && pathname === `/guide/${jobId}`) {
      clearTask();
    }
  }, [status, pathname, jobId, clearTask]);

  if (status === "idle") return null;

  const currentStep = progressDetail?.step_index ?? (status === "completed" ? 4 : 1);
  const percent = Math.min(100, Math.max(0, progressDetail?.percent ?? (status === "completed" ? 100 : 10)));
  const totalChapters = progressDetail?.total_chapters ?? 0;
  const completedChapters = progressDetail?.chapters_completed ?? 0;
  const currentChapter = progressDetail?.current_chapter;
  const finalDuration = (typeof generationTimeSec === "number" && generationTimeSec > 0) ? generationTimeSec : elapsedSeconds;

  return (
    <div className="fixed bottom-4 right-4 left-4 sm:left-auto sm:w-96 z-50 transition-all duration-300">
      <div className={`bg-surface border border-border-subtle shadow-2xl rounded-2xl overflow-hidden transition-all duration-300 backdrop-blur-md bg-opacity-95 ${expanded ? "p-5" : "p-4"}`}>

        {/* Header (Always visible) */}
        <div
          className="flex items-center justify-between cursor-pointer select-none"
          onClick={() => setExpanded(!expanded)}
        >
          <div className="flex items-center gap-3 min-w-0">
            {status === "processing" && (
              <div className="relative flex items-center justify-center shrink-0">
                <Loader2 className="animate-spin text-primary" size={22} />
              </div>
            )}
            {status === "completed" && <CheckCircle2 className="text-emerald-500 shrink-0" size={22} />}
            {status === "failed" && <XCircle className="text-error shrink-0" size={22} />}
            {status === "cancelled" && <XCircle className="text-muted-foreground shrink-0" size={22} />}

            <div className="flex flex-col min-w-0">
              <div className="flex items-center gap-2">
                <span className="font-bold text-sm text-text-primary tracking-tight">
                  {status === "processing" ? "가이드 생성 중" :
                   status === "completed" ? "가이드 생성 완료!" :
                   status === "cancelled" ? "생성 중단됨" : "생성 실패"}
                </span>
                {status === "processing" && (
                  <span className="text-xs font-semibold text-primary px-1.5 py-0.5 rounded bg-primary/10">
                    {percent}%
                  </span>
                )}
              </div>

              {/* Collapsed Subtext */}
              {!expanded && (
                <p className="text-xs text-muted-foreground truncate max-w-[200px] mt-0.5">
                  {status === "processing"
                    ? (currentChapter ? `[${completedChapters}/${totalChapters}] ${currentChapter}` : (progressDetail?.text || progressText || "요청을 준비 중입니다..."))
                    : status === "failed"
                    ? (errorMessage || "오류가 발생했습니다")
                    : status === "completed"
                    ? `총 ${formatDurationKorean(finalDuration)} 소요 · 학습 가이드 완성`
                    : "생성이 중단되었습니다"}
                </p>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {status === "processing" && (
              <div className="flex items-center gap-1 text-[11px] font-mono text-muted-foreground bg-surface-container-low px-2 py-0.5 rounded-full border border-border-subtle">
                <Clock size={11} />
                <span>{formatTime(elapsedSeconds)}</span>
              </div>
            )}
            {status === "completed" && (
              <div className="flex items-center gap-1 text-[11px] font-medium text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 px-2.5 py-0.5 rounded-full border border-emerald-500/20">
                <Clock size={11} />
                <span>{formatDurationKorean(finalDuration)} 소요</span>
              </div>
            )}
            <button
              className="text-muted-foreground hover:text-text-primary p-1 rounded-lg hover:bg-surface-variant transition-colors"
              aria-label={expanded ? "위젯 접기" : "위젯 펼치기"}
            >
              {expanded ? <ChevronDown size={18} /> : <ChevronUp size={18} />}
            </button>
          </div>
        </div>

        {/* Global Progress Bar (Always visible during processing) */}
        {status === "processing" && (
          <div className="w-full bg-surface-container-high rounded-full h-1.5 mt-3 overflow-hidden">
            <div
              className="bg-gradient-to-r from-primary/80 to-primary h-1.5 rounded-full transition-all duration-500 ease-out"
              style={{ width: `${percent}%` }}
            />
          </div>
        )}

        {/* Expanded Detailed Content */}
        {expanded && (
          <div className="mt-4 pt-4 border-t border-border-subtle animate-in fade-in slide-in-from-top-2 space-y-4">

            {/* Completion Summary Card with Total Duration */}
            {status === "completed" && (
              <div className="p-3 bg-emerald-500/10 border border-emerald-500/20 rounded-xl space-y-1.5 animate-in fade-in">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5 font-bold text-xs text-text-primary">
                    <Sparkles size={14} className="text-emerald-500" />
                    <span>학습 가이드 생성 완료</span>
                  </div>
                  <div className="flex items-center gap-1 font-semibold text-emerald-600 dark:text-emerald-400 bg-emerald-500/15 px-2 py-0.5 rounded-full text-[11px]">
                    <Clock size={11} />
                    <span>총 {formatDurationKorean(finalDuration)} 소요</span>
                  </div>
                </div>
                <p className="text-[11px] text-muted-foreground leading-relaxed">
                  모든 챕터와 인터랙티브 학습 도구가 준비되었습니다.
                </p>
              </div>
            )}

            {/* 4-Step Checklist */}
            <div className="space-y-2.5">
              <div className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">
                진행 단계 ({currentStep} / 4)
              </div>

              <div className="space-y-2">
                {STEPS.map((step) => {
                  const isDone = status === "completed" || currentStep > step.index;
                  const isCurrent = status === "processing" && currentStep === step.index;
                  const isPending = currentStep < step.index && status !== "completed";
                  const StepIcon = step.icon;

                  return (
                    <div
                      key={step.index}
                      className={`flex items-start gap-2.5 p-2 rounded-xl text-xs transition-all ${
                        isCurrent
                          ? "bg-primary/10 border border-primary/20 text-text-primary"
                          : isDone
                          ? "text-text-secondary bg-surface-container-low/50"
                          : "text-muted-foreground/60"
                      }`}
                    >
                      <div className="mt-0.5 shrink-0">
                        {isDone ? (
                          <CheckCircle2 size={16} className="text-emerald-500" />
                        ) : isCurrent ? (
                          <Loader2 size={16} className="animate-spin text-primary" />
                        ) : (
                          <div className="w-4 h-4 rounded-full border border-border-subtle flex items-center justify-center text-[10px] text-muted-foreground font-mono">
                            {step.index}
                          </div>
                        )}
                      </div>

                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between">
                          <span className={`font-semibold ${isCurrent ? "text-primary" : ""}`}>
                            {step.title}
                          </span>
                          {step.index === 3 && totalChapters > 0 && (
                            <span className="text-[11px] font-mono text-muted-foreground ml-2">
                              {completedChapters} / {totalChapters}
                            </span>
                          )}
                          {step.index === 4 && status === "completed" && (
                            <span className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400 ml-2">
                              완료 ({formatDurationKorean(finalDuration)})
                            </span>
                          )}
                        </div>

                        {/* Step 3 Active: Highlight Current Chapter Name */}
                        {isCurrent && step.index === 3 && (
                          <div className="mt-1.5 p-2 rounded-lg bg-surface border border-border-subtle text-[11px] space-y-1">
                            <div className="text-muted-foreground flex items-center gap-1 font-medium">
                              <Sparkles size={11} className="text-primary" />
                              <span>작성 중인 챕터:</span>
                            </div>
                            <div className="font-semibold text-text-primary truncate">
                              {currentChapter || "첫 번째 챕터 분석 및 집필 중..."}
                            </div>
                            {totalChapters > 0 && (
                              <div className="w-full bg-surface-container-high rounded-full h-1 mt-1 overflow-hidden">
                                <div
                                  className="bg-primary h-1 rounded-full transition-all duration-300"
                                  style={{ width: `${Math.min(100, Math.round((completedChapters / totalChapters) * 100))}%` }}
                                />
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Error Message if failed */}
            {status === "failed" && errorMessage && (
              <div className="p-3 bg-error-container/20 border border-error/30 rounded-xl text-xs text-error space-y-1">
                <div className="font-bold flex items-center gap-1.5">
                  <XCircle size={14} /> 생성 실패 원인
                </div>
                <p className="text-[11px] leading-relaxed break-words opacity-90">
                  {errorMessage}
                </p>
              </div>
            )}

            {/* Action Buttons */}
            {status === "processing" && (
              <button
                onClick={(e) => { e.stopPropagation(); cancelTask(); }}
                className="w-full bg-error-container/20 hover:bg-error-container/30 text-error text-xs font-semibold py-2 rounded-xl transition-colors flex items-center justify-center gap-1.5 border border-error/20"
              >
                <X size={14} /> 작업 중단하기
              </button>
            )}

            {status === "completed" && (
              <div className="flex gap-2">
                <button
                  onClick={() => {
                    clearTask();
                    router.push(`/guide/${jobId}`);
                  }}
                  className="flex-1 flex items-center justify-center gap-1.5 bg-foreground hover:opacity-90 text-background text-xs font-semibold py-2.5 rounded-xl transition-opacity shadow-sm"
                >
                  가이드 보러가기 <ExternalLink size={14} />
                </button>
                <button
                  onClick={() => clearTask()}
                  className="px-4 bg-surface-container-low hover:bg-surface-container text-text-secondary text-xs font-semibold py-2.5 rounded-xl transition-colors border border-border-subtle"
                >
                  닫기
                </button>
              </div>
            )}

            {(status === "failed" || status === "cancelled") && (
              <button
                onClick={() => clearTask()}
                className="w-full bg-surface-container-low hover:bg-surface-container text-text-secondary text-xs font-semibold py-2 rounded-xl transition-colors border border-border-subtle"
              >
                닫기
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
