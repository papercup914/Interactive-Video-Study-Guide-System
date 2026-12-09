"use client";

import React, { createContext, useContext, useState, useEffect, ReactNode } from "react";
import { useRouter } from "next/navigation";
import { apiFetch } from "@/lib/apiClient";

const MAX_POLL_DURATION_MS = 15 * 60 * 1000; // P1-04: 최대 15분 폴링 상한
const MAX_CONSECUTIVE_POLL_ERRORS = 15; // 연속 15회(약 30초) 통신/오류 시 중단

export interface ProgressDetail {
  step_index: number;
  total_steps: number;
  step_title: string;
  percent: number;
  text: string;
  current_chapter?: string | null;
  chapters_completed: number;
  total_chapters: number;
}

interface TaskContextType {
  jobId: string | null;
  isGenerating: boolean;
  progressText: string;
  progressDetail: ProgressDetail | null;
  elapsedSeconds: number;
  generationTimeSec: number | null;
  errorMessage: string | null;
  status: "idle" | "processing" | "completed" | "failed" | "cancelled";
  startTask: (id: string) => void;
  clearTask: () => void;
  cancelTask: () => void;
}

const TaskContext = createContext<TaskContextType | undefined>(undefined);

export function TaskProvider({ children }: { children: ReactNode }) {
  const [jobId, setJobId] = useState<string | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [progressText, setProgressText] = useState("");
  const [progressDetail, setProgressDetail] = useState<ProgressDetail | null>(null);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [generationTimeSec, setGenerationTimeSec] = useState<number | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [status, setStatus] = useState<"idle" | "processing" | "completed" | "failed" | "cancelled">("idle");
  const router = useRouter();

  // 실시간 경과 시간 타이머
  useEffect(() => {
    let timer: NodeJS.Timeout;
    if (isGenerating) {
      timer = setInterval(() => {
        setElapsedSeconds((prev) => prev + 1);
      }, 1000);
    }
    return () => clearInterval(timer);
  }, [isGenerating]);

  useEffect(() => {
    let intervalId: NodeJS.Timeout;
    const pollStartedAt = Date.now();
    let consecutiveErrors = 0;

    if (isGenerating && jobId) {
      intervalId = setInterval(async () => {
        if (Date.now() - pollStartedAt > MAX_POLL_DURATION_MS) {
          clearInterval(intervalId);
          setIsGenerating(false);
          setStatus("failed");
          setErrorMessage("작업 응답 시간이 초과되었습니다(15분). 잠시 후 다시 시도해주세요.");
          setProgressText("작업 시간 초과로 폴링이 중단되었습니다.");
          return;
        }

        try {
          const res = await apiFetch(`/api/guide/status/${jobId}`);
          if (res.ok) {
            consecutiveErrors = 0;
            const data = await res.json();
            setProgressText(data.progress || "진행 중...");
            
            if (data.progress_detail) {
              setProgressDetail(data.progress_detail);
            } else if (data.status === "completed") {
              setProgressDetail({
                step_index: 4,
                total_steps: 4,
                step_title: "가이드 완성",
                percent: 100,
                text: "가이드 생성 완료!",
                chapters_completed: 0,
                total_chapters: 0
              });
            }
            
            if (data.status === "completed") {
              if (typeof data.generation_time_sec === "number") {
                setGenerationTimeSec(data.generation_time_sec);
              }
              setStatus("completed");
              setIsGenerating(false);
              clearInterval(intervalId);
            } else if (data.status === "failed") {
              setStatus("failed");
              setIsGenerating(false);
              if (data.error) {
                const firstLine = data.error.split("\n")[0];
                setErrorMessage(firstLine);
              }
              clearInterval(intervalId);
            } else if (data.status === "cancelled") {
              setStatus("cancelled");
              setIsGenerating(false);
              clearInterval(intervalId);
            } else {
              setStatus("processing");
            }
          } else {
            consecutiveErrors += 1;
            // Error handling for non-200
            try {
              const err = await res.json();
              if (err.detail === "Job not found" || res.status === 401 || res.status === 404) {
                clearInterval(intervalId);
                setIsGenerating(false);
                setStatus("failed");
                setErrorMessage(res.status === 401 ? "로그인이 필요합니다." : "작업을 찾을 수 없습니다.");
                setProgressText("작업을 찾을 수 없습니다. (서버 재시작 또는 인증 만료)");
                return;
              }
            } catch (e) {
              // Ignore non-JSON proxy errors
            }
            if (consecutiveErrors >= MAX_CONSECUTIVE_POLL_ERRORS) {
              clearInterval(intervalId);
              setIsGenerating(false);
              setStatus("failed");
              setErrorMessage("서버 응답 오류가 지속되어 진행 상태 확인을 중단했습니다.");
              setProgressText("서버 응답 오류로 중단되었습니다.");
            }
          }
        } catch (e) {
          consecutiveErrors += 1;
          console.error("Polling error", e);
          if (consecutiveErrors >= MAX_CONSECUTIVE_POLL_ERRORS) {
            clearInterval(intervalId);
            setIsGenerating(false);
            setStatus("failed");
            setErrorMessage("네트워크 연결이 불안정하여 진행 상태 확인을 중단했습니다.");
            setProgressText("네트워크 오류로 중단되었습니다.");
          }
        }
      }, 2000);
    }

    return () => clearInterval(intervalId);
  }, [isGenerating, jobId]);

  const startTask = (id: string) => {
    setJobId(id);
    setIsGenerating(true);
    setStatus("processing");
    setProgressText("요청을 준비 중입니다...");
    setElapsedSeconds(0);
    setGenerationTimeSec(null);
    setProgressDetail({
      step_index: 1,
      total_steps: 4,
      step_title: "준비 및 분석",
      percent: 5,
      text: "요청을 준비 중입니다...",
      chapters_completed: 0,
      total_chapters: 0
    });
  };

  const clearTask = () => {
    setJobId(null);
    setIsGenerating(false);
    setStatus("idle");
    setProgressText("");
    setProgressDetail(null);
    setElapsedSeconds(0);
    setGenerationTimeSec(null);
    setErrorMessage(null);
  };

  const cancelTask = async () => {
    if (jobId) {
      try {
        await apiFetch(`/api/guide/${jobId}/cancel`, { method: "POST" });
        setStatus("cancelled");
        setIsGenerating(false);
        setProgressText("작업이 중단되었습니다.");
      } catch (e) {
        console.error("Cancel failed", e);
      }
    }
  };

  return (
    <TaskContext.Provider value={{ 
      jobId, 
      isGenerating, 
      progressText, 
      progressDetail, 
      elapsedSeconds, 
      generationTimeSec,
      errorMessage, 
      status, 
      startTask, 
      clearTask, 
      cancelTask 
    }}>
      {children}
    </TaskContext.Provider>
  );
}

export function useTask() {
  const context = useContext(TaskContext);
  if (context === undefined) {
    throw new Error("useTask must be used within a TaskProvider");
  }
  return context;
}
