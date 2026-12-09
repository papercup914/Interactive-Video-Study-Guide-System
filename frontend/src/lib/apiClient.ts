"use client";

import { createClient } from "@/utils/supabase/client";

/**
 * 공통 인증 API 호출 헬퍼 (P1-13).
 * 현재 Supabase 세션의 access_token을 조회해 Authorization: Bearer 헤더를 자동 첨부합니다.
 */
export async function apiFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);

  if (!headers.has("Authorization")) {
    try {
      const supabase = createClient();
      const { data: { session } } = await supabase.auth.getSession();
      if (session?.access_token) {
        headers.set("Authorization", `Bearer ${session.access_token}`);
      }
    } catch (err) {
      console.warn("[apiFetch] Failed to read Supabase session token:", err);
    }
  }

  return fetch(input, {
    ...init,
    headers,
  });
}
