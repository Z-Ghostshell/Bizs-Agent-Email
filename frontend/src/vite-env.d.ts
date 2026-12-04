/// <reference types="vite/client" />

declare global {
  interface Window {
    config: {
      environment: string;
      apiUrl: string;
    };
  }
}

export {};
