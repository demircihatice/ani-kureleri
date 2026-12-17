import { apiIstegi } from './apiClient';

export async function hesabimiSil(onay: string) {
  return apiIstegi<{ deleted: boolean }>('/v1/me', { yontem: 'DELETE', govde: { confirmation: onay } });
}
