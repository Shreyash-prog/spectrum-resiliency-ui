import { describe, expect, it } from 'vitest'
import { shortConnName } from './analysisSources'

describe('shortConnName', () => {
  it('uses the connection key as the short code', () => {
    expect(shortConnName({ name: 'SBEDW', label: 'Production SBEDW (service account CCAP)' })).toBe('SBEDW')
    expect(shortConnName({ name: 'pedw', label: 'x' })).toBe('PEDW')
  })
  it('drops the CHARTER_ schema prefix but keeps variants apart', () => {
    expect(shortConnName({ name: 'CHARTER_DEDW', label: 'Dev Enterprise Data Warehouse' })).toBe('DEDW')
    expect(shortConnName({ name: 'CHARTER_SB_DEDW', label: 'Dev DEDW (CHARTER_SB sandbox)' })).toBe('SB_DEDW')
    expect(shortConnName({ name: 'CHARTER_HR_DODS', label: 'x' })).toBe('HR_DODS')
  })
  it('falls back to the first words of the label, and to empty', () => {
    expect(shortConnName({ name: '', label: 'Production Enterprise Data Warehouse' })).toBe('Production Enterprise')
    expect(shortConnName(null)).toBe('')
  })
})
