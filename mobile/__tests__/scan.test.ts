import {crc16, parseEthQr} from '../src/lib/ethqr';
import {parseScan} from '../src/lib/scan';
import codes from './fixtures/ethqr.json';

const ID = '0b6f6b8e-3c1a-4c55-9a8e-2f7b1d9c4e10';

describe('parseScan', () => {
  it('understands every Bilyon QR and link', () => {
    expect(parseScan('bilyon://pay/@Meron_T')).toEqual({screen: 'Send', params: {handle: 'meron_t'}});
    expect(parseScan('482915')).toEqual({screen: 'PayMerchant', params: {shortCode: '482915'}});
    expect(parseScan('bilyon://pay/merchant/123456')).toEqual({screen: 'PayMerchant', params: {shortCode: '123456'}});
    expect(parseScan(`https://pay.example.et/checkout/${ID}`)).toEqual({screen: 'Checkout', params: {id: ID}});
    expect(parseScan(`bilyon://checkout/${ID.toUpperCase()}`)).toEqual({screen: 'Checkout', params: {id: ID}});
    expect(parseScan('https://pay.example.et/l/Ab3kX9qp')).toEqual({screen: 'PayLink', params: {slug: 'Ab3kX9qp'}});
    expect(parseScan('bilyon://link/Ab3kX9qp?utm=1')).toEqual({screen: 'PayLink', params: {slug: 'Ab3kX9qp'}});
    expect(parseScan(`https://x.example/i/${ID}`)).toEqual({screen: 'Invoice', params: {id: ID}});
    expect(parseScan(`bilyon://subscribe/${ID}`)).toEqual({screen: 'Subscribe', params: {planId: ID}});
    const secret = 'sGk2_o9uQe0pX1yZ3-aaBB';
    expect(parseScan(`https://pay.example.et/l/${ID}#${secret}`)).toEqual({screen: 'Claim', params: {id: ID, secret}});
    expect(parseScan(`bilyon://claim/${ID}#${secret}`)).toEqual({screen: 'Claim', params: {id: ID, secret}});
  });

  it('rejects anything else', () => {
    for (const bad of ['', 'hello', '12345', '1234567', 'https://evil.example/', 'bilyon://pay/@a',
      `https://pay.example.et/l/${ID}`, 'javascript:alert(1)', 'https://pay.example.et/subscribe/' + ID,
      'https://x.example/pay/@meron']) {
      expect(parseScan(bad)).toBeNull();
    }
  });
});

describe("Ethiopia's shared QR codes, written by our own server", () => {
  it('opens the till or the exact payment', () => {
    expect(crc16('123456789')).toBe('29B1');
    expect(parseScan(codes.counter)).toEqual({screen: 'PayMerchant', params: {shortCode: '177629'}});
    expect(parseScan(codes.payment)).toEqual({screen: 'Checkout', params: {id: 'fe0d86e7-948e-415d-8292-3907c8a19b2a'}});
    expect(parseEthQr(codes.payment)).toMatchObject({name: "Kaldi's Coffee", amount: 125050, reference: 'BL53QH2RYOVJ'});
  });
  it("recognises another bank's code without treating it as ours", () => {
    expect(parseScan(codes.other_bank)).toBeNull();
    expect(parseEthQr(codes.other_bank)).toMatchObject({name: 'Shoa Supermarket', bank: 'CBETETAA', amount: 8000});
  });
  it('refuses a code somebody changed', () => {
    expect(parseEthQr(codes.counter.replace('177629', '177620'))).toBeNull();
    expect(parseScan(codes.payment.replace('1250.50', '9250.50'))).toBeNull();
    expect(parseEthQr(codes.counter + 'x')).toBeNull();
  });
});
