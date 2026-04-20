import { useCallback, useEffect, useState } from 'react'

export interface AudioInputDevice {
  deviceId: string
  label: string
}

export const PREFERRED_DEVICE_KEY = 'voice-chat:preferred-input'

/** Read the saved preferred device id from localStorage. useAudioCapture
 *  calls this on start() so the picker's choice takes effect on next mic arm. */
export function getPreferredDeviceId(): string | null {
  try { return localStorage.getItem(PREFERRED_DEVICE_KEY) } catch { return null }
}

export function setPreferredDeviceId(id: string | null) {
  try {
    if (id) localStorage.setItem(PREFERRED_DEVICE_KEY, id)
    else localStorage.removeItem(PREFERRED_DEVICE_KEY)
  } catch { /* storage disabled */ }
}

/** Hook used by Settings to list + pick the mic input.
 *
 * Labels are only populated AFTER the user has granted mic permission at
 * least once in this origin. The first time Settings opens before any
 * session, labels may be empty; we still show the list so the user can
 * at least see there are N devices, and Chrome will reveal labels once
 * permission is granted by the Start-listening flow. */
export function useInputDevices() {
  const [devices, setDevices] = useState<AudioInputDevice[]>([])
  const [deviceId, setDeviceIdState] = useState<string | null>(() => getPreferredDeviceId())

  const refresh = useCallback(async () => {
    try {
      const all = await navigator.mediaDevices.enumerateDevices()
      setDevices(
        all
          .filter(d => d.kind === 'audioinput')
          .map(d => ({ deviceId: d.deviceId, label: d.label || 'Microphone' }))
      )
    } catch {
      setDevices([])
    }
  }, [])

  const setDeviceId = useCallback((id: string | null) => {
    setDeviceIdState(id)
    setPreferredDeviceId(id)
  }, [])

  useEffect(() => {
    refresh()
    const handler = () => refresh()
    navigator.mediaDevices?.addEventListener?.('devicechange', handler)
    return () => navigator.mediaDevices?.removeEventListener?.('devicechange', handler)
  }, [refresh])

  return { devices, deviceId, setDeviceId, refresh }
}
