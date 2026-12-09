"use client";

import React, { useState, useEffect } from 'react';
import { HelpCircle, Send, MessageSquare, AlertTriangle, Lightbulb, Loader2, CheckCircle2 } from 'lucide-react';
import { apiFetch } from '@/lib/apiClient';

interface FeynmanData {
  tag_team_scenario: string;
  target_persona: string;
  initial_ai_message: string;
  concept_summary: string;
}

interface FeynmanVerdict {
  correct_points: string[];
  missing_key_ideas: string[];
  misconceptions: string[];
  next_question: string;
  mastery: 'needs_work' | 'partial' | 'solid';
  feedback_summary: string;
}

interface ChatItem {
  role: 'ai' | 'user';
  text: string;
  verdict?: FeynmanVerdict;
}

import { InteractiveWidgetBase } from './InteractiveWidgetBase';

export default function MDXFeynman(props: { children?: React.ReactNode }) {
  return (
    <InteractiveWidgetBase<FeynmanData>
      fallbackName="파인만 학습 위젯"
      render={(data) => <FeynmanUI data={data} />}
      validate={(data) => Boolean(data && typeof data === 'object')}
    >
      {props.children}
    </InteractiveWidgetBase>
  );
}

function FeynmanUI({ data }: { data: FeynmanData }) {
  const [inputText, setInputText] = useState('');
  const [strikes, setStrikes] = useState(0);
  const [showSos, setShowSos] = useState(false);
  const [isMastered, setIsMastered] = useState(false);
  const [isEvaluating, setIsEvaluating] = useState(false);
  const [chatHistory, setChatHistory] = useState<ChatItem[]>([
    { role: 'ai', text: data.initial_ai_message || '이 개념을 나만의 언어로 쉽게 설명해 볼까요?' }
  ]);
  const [errorMsg, setErrorMsg] = useState('');

  // Volatile State Protection (localStorage)
  const summaryPrefix = (data.concept_summary && typeof data.concept_summary === 'string') 
    ? data.concept_summary.substring(0, 20) 
    : 'default';
  const storageKey = `feynman_draft_${summaryPrefix}`;
  
  useEffect(() => {
    const saved = localStorage.getItem(storageKey);
    if (saved) setInputText(saved);
  }, [storageKey]);

  const handleInputChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    setInputText(val);
    localStorage.setItem(storageKey, val);
    if (errorMsg) setErrorMsg('');
  };

  const handleSubmit = async () => {
    if (showSos || isEvaluating || isMastered) return;

    const trimmed = inputText.trim();
    const uniqueChars = new Set(trimmed.replace(/\s+/g, '').split('')).size;
    // 저엔트로피/단문 입력 차단
    if (trimmed.length < 5 || uniqueChars < 3) {
      setErrorMsg("조금만 더 구체적으로 설명해 주시겠어요? 막막하다면 SOS 버튼을 눌러주세요!");
      return;
    }

    const attemptNum = strikes + 1;
    const newUserMsg: ChatItem = { role: 'user', text: trimmed };
    setChatHistory((prev) => [...prev, newUserMsg]);
    setInputText('');
    localStorage.removeItem(storageKey);
    setIsEvaluating(true);
    setErrorMsg('');

    try {
      const res = await apiFetch('/api/discussion/feynman/evaluate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          concept_summary: data.concept_summary || '',
          user_explanation: trimmed,
          target_persona: data.target_persona || '',
          scenario: data.tag_team_scenario || '',
          attempt: attemptNum,
        }),
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `평가 요청 실패 (${res.status})`);
      }

      const verdict: FeynmanVerdict = await res.json();
      setChatHistory((prev) => [
        ...prev,
        {
          role: 'ai',
          text: verdict.feedback_summary,
          verdict,
        },
      ]);

      if (verdict.mastery === 'solid') {
        setIsMastered(true);
      } else if (attemptNum >= 2) {
        setShowSos(true);
      } else {
        setStrikes(attemptNum);
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'AI 평가 서버와 통신하지 못했습니다.';
      setErrorMsg(msg);
    } finally {
      setIsEvaluating(false);
    }
  };

  const handleSos = () => {
    setShowSos(true);
    setChatHistory((prev) => [...prev, { role: 'ai', text: "제가 도와드릴게요! 아래 핵심 개념 요약을 참고해 보세요." }]);
    localStorage.removeItem(storageKey);
  };

  return (
    <div className="border-2 border-primary/20 bg-card rounded-2xl overflow-hidden shadow-lg shadow-primary/5 transition-all my-8">
      <div className="bg-primary/10 p-4 flex items-center gap-3 border-b border-primary/10">
        <div className="bg-primary/20 text-primary p-2 rounded-full flex-shrink-0">
          <MessageSquare className="w-5 h-5" />
        </div>
        <h3 className="font-bold text-lg text-foreground m-0">
          사고 실험: {data.target_persona} 눈높이에 맞춰보기
        </h3>
      </div>
      
      <div className="p-4 bg-muted/30 border-b border-border/50 text-sm text-muted-foreground italic flex items-center gap-2">
        <Lightbulb className="w-4 h-4 text-amber-500 flex-shrink-0" />
        {data.tag_team_scenario}
      </div>
      
      <div className="p-6">
        <div className="flex flex-col gap-4 mb-6">
          {chatHistory.map((msg, idx) => (
            <div key={idx} className={`flex ${msg.role === 'ai' ? 'justify-start' : 'justify-end'}`}>
              <div className={`max-w-[85%] rounded-2xl p-4 ${msg.role === 'ai' ? 'bg-primary/10 text-foreground rounded-tl-sm' : 'bg-primary text-primary-foreground rounded-tr-sm'}`}>
                <p className="m-0 font-medium leading-relaxed">{msg.text}</p>
                {msg.verdict && (
                  <div className="mt-3 pt-3 border-t border-primary/15 space-y-2 text-xs">
                    {msg.verdict.correct_points.length > 0 && (
                      <div>
                        <span className="font-bold text-emerald-600 dark:text-emerald-400">잘 짚은 부분:</span>
                        <ul className="list-disc pl-4 mt-1 space-y-0.5">
                          {msg.verdict.correct_points.map((pt, i) => <li key={i}>{pt}</li>)}
                        </ul>
                      </div>
                    )}
                    {msg.verdict.missing_key_ideas.length > 0 && (
                      <div>
                        <span className="font-bold text-amber-600 dark:text-amber-400">보완할 핵심:</span>
                        <ul className="list-disc pl-4 mt-1 space-y-0.5">
                          {msg.verdict.missing_key_ideas.map((pt, i) => <li key={i}>{pt}</li>)}
                        </ul>
                      </div>
                    )}
                    {msg.verdict.misconceptions.length > 0 && (
                      <div>
                        <span className="font-bold text-rose-600 dark:text-rose-400">바로잡을 부분:</span>
                        <ul className="list-disc pl-4 mt-1 space-y-0.5">
                          {msg.verdict.misconceptions.map((pt, i) => <li key={i}>{pt}</li>)}
                        </ul>
                      </div>
                    )}
                    {msg.verdict.next_question && msg.verdict.mastery !== 'solid' && (
                      <p className="m-0 pt-1 font-semibold text-primary">
                        다음 질문: {msg.verdict.next_question}
                      </p>
                    )}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>

        {isMastered && (
          <div className="mb-4 p-4 rounded-xl bg-emerald-500/10 border border-emerald-500/20 flex items-center gap-2 text-emerald-700 dark:text-emerald-300 font-semibold text-sm">
            <CheckCircle2 className="w-5 h-5 flex-shrink-0" />
            핵심 개념을 자신의 언어로 명확히 설명했습니다.
          </div>
        )}

        {!showSos && !isMastered && (
          <div className="flex flex-col gap-3">
            <textarea 
              value={inputText}
              onChange={handleInputChange}
              disabled={isEvaluating}
              placeholder="여기에 설명을 이어 적어주세요..."
              className="w-full min-h-[100px] p-4 rounded-xl border-2 border-border/50 focus:border-primary focus:ring-2 focus:ring-primary/20 outline-none transition-all bg-background resize-none font-medium disabled:opacity-60"
            />
            {errorMsg && (
              <div className="text-red-500 text-sm flex items-center gap-1 font-bold">
                <AlertTriangle className="w-4 h-4" /> {errorMsg}
              </div>
            )}
            <div className="flex gap-3 justify-end mt-2">
              <button 
                onClick={handleSos}
                disabled={isEvaluating}
                className="px-5 py-2.5 rounded-xl font-bold text-muted-foreground hover:bg-muted transition-colors flex items-center gap-2 disabled:opacity-50"
              >
                <HelpCircle className="w-4 h-4" />
                모르겠어요 (SOS)
              </button>
              <button 
                onClick={handleSubmit}
                disabled={isEvaluating}
                className="px-6 py-2.5 rounded-xl font-bold bg-primary text-primary-foreground hover:bg-primary/90 transition-colors flex items-center gap-2 disabled:opacity-50"
              >
                {isEvaluating ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                {isEvaluating ? 'AI 평가 중...' : '설명 전달하기'}
              </button>
            </div>
          </div>
        )}

        {showSos && (
          <div className="mt-4 p-5 rounded-xl bg-amber-500/10 border border-amber-500/20 animate-in slide-in-from-top-2 fade-in duration-300">
            <h4 className="font-bold mb-3 text-amber-600 dark:text-amber-400 flex items-center gap-2">
              <Lightbulb className="w-5 h-5" /> 
              핵심 개념 요약
            </h4>
            <p className="text-foreground/90 m-0 leading-relaxed font-medium">
              {data.concept_summary}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
