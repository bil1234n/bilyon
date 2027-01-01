/** Money out to a bank account, telebirr or M-PESA: which one, whose account, how much, confirm. */
import React, {useEffect, useRef, useState} from 'react';
import {View} from 'react-native';
import type {Bank, BankPayee, BankTransferItem} from '../../api/client';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {groupDigits} from '../../lib/bank';
import {uuidv4} from '../../lib/bytes';
import {formatMinor, formatShort} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {
  Avatar, Banner, Button, Card, Divider, EmptyState, ListItem, Row, Screen, Section, SkeletonList, Text, TextField,
} from '../../ui/components';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {Detail} from '../merchant/CheckoutScreen';
import {SuccessView} from './SuccessView';

type Step = 'bank' | 'account' | 'amount' | 'review' | 'done';

export function ToBankScreen({navigation}: MainScreenProps<'ToBank'>): React.JSX.Element {
  const t = useTheme();
  const {api, me, refresh} = useApp();
  const confirm = useConfirm();
  const [step, setStep] = useState<Step>('bank');
  const [banks, setBanks] = useState<Bank[] | null>(null);
  const [recent, setRecent] = useState<BankPayee[]>([]);
  const [bank, setBank] = useState<Bank | null>(null);
  const [account, setAccount] = useState('');
  const [payee, setPayee] = useState<(BankPayee & {fee: number}) | null>(null);
  const [amount, setAmount] = useState('0');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<BankTransferItem | null>(null);
  const key = useRef(uuidv4());

  useEffect(() => {
    api.bankTransfers().then(r => {
      setBanks(r.banks);
      setRecent(r.recent);
    }).catch(e => setError(errorText(e)));
  }, [api]);

  const wallet = me?.accounts.find(a => a.kind === 'USER_WALLET' && a.currency === 'ETB');
  const minor = toMinor(amount, 'ETB');
  const fee = payee?.fee ?? 0;
  const short = !!wallet && minor > 0 && minor + fee > wallet.balance;

  async function find(code: string, number: string): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      setPayee(await api.lookUpAccount(code, number));
      setStep('amount');
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function send(): Promise<void> {
    if (!payee) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const r = await api.withStepUp(confirm({title: `Send to ${payee.account_name}`, avatar: payee.account_name,
        subtitle: `${payee.bank_name}, ${groupDigits(payee.account_number)}`, amount: minor + fee, currency: 'ETB'}),
      tok => api.sendToBank({bank: payee.bank, account_number: payee.account_number, account_name: payee.account_name,
        amount: minor, note}, key.current, tok));
      void refresh();
      if (r.status === 'returned') {
        key.current = uuidv4();
        setError(r.reason ?? 'The bank didn\'t take it. The money is still in your wallet.');
        return;
      }
      setSent(r);
      setStep('done');
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const back = () => {
    setError(null);
    if (step === 'bank') {
      navigation.goBack();
    } else {
      setStep(step === 'review' ? 'amount' : step === 'amount' && account ? 'account' : 'bank');
    }
  };

  if (step === 'done' && sent) {
    return (
      <Screen scroll={false}>
        <SuccessView title={`On its way to ${sent.account_name}`} amount={formatMinor(sent.amount, 'ETB')}
                     subtitle={`${sent.bank_name} usually takes a few minutes. We'll tell you when it arrives, and it comes back if it can't.`}
                     onDone={() => navigation.goBack()} secondary={{label: 'See the receipt',
                       onPress: () => navigation.replace('TransactionDetail', {entryId: sent.entry_id})}} />
      </Screen>
    );
  }

  if (step === 'bank') {
    return (
      <Screen title="To a bank" onBack={back}>
        {error ? <View style={{marginBottom: 14}}><Banner tone="danger" title={error} /></View> : null}
        {recent.length ? (
          <Section title="Sent before">
            <Card padded={false} style={{paddingHorizontal: 16}}>
              {recent.map((r, i) => (
                <View key={r.bank + r.account_number}>
                  {i ? <Divider inset={56} /> : null}
                  <ListItem title={r.account_name} subtitle={`${r.bank_name}, ${groupDigits(r.account_number)}`} chevron
                            left={<Avatar name={r.account_name} />} onPress={() => {
                              setBank((banks ?? []).find(b => b.code === r.bank) ?? null);
                              setAccount('');
                              if (!busy) {
                                void find(r.bank, r.account_number);
                              }
                            }} />
                </View>
              ))}
            </Card>
          </Section>
        ) : null}
        {banks === null ? (error ? <EmptyState icon="bank" title="No banks to show" message="Try again in a moment." /> : <SkeletonList rows={6} />) : (
          (['wallet', 'bank'] as const).map(kind => (
            <Section key={kind} title={kind === 'wallet' ? 'Mobile money' : 'Banks'}>
              <Card padded={false} style={{paddingHorizontal: 16}}>
                {banks.filter(b => b.kind === kind).map((b, i) => (
                  <View key={b.code}>
                    {i ? <Divider inset={56} /> : null}
                    <ListItem title={b.name} chevron testID={`bank-${b.code}`}
                              left={<Avatar name={b.code} icon={kind === 'wallet' ? 'phone' : 'bank'} />} onPress={() => {
                                setBank(b);
                                setAccount('');
                                setError(null);
                                setStep('account');
                              }} />
                  </View>
                ))}
              </Card>
            </Section>
          ))
        )}
      </Screen>
    );
  }

  if (step === 'account' && bank) {
    return (
      <Screen title={bank.name} onBack={back} footer={(
        <Button title="Continue" loading={busy} disabled={account.replace(/\D/g, '').length < 8}
                onPress={() => void find(bank.code, account)} />
      )}>
        <TextField label={bank.label} value={groupDigits(account)} onChangeText={v => {
          setAccount(v.replace(/\D/g, '').slice(0, 16));
          setError(null);
        }} keyboardType="number-pad" autoFocus accessibilityLabel={bank.label} icon={bank.kind === 'wallet' ? 'phone' : 'bank'} />
        {error ? <Banner tone="danger" title={error} />
          : <Text variant="callout" tone="muted">We ask {bank.name} whose it is, so you can check before you send.</Text>}
      </Screen>
    );
  }

  const who = payee ? (
    <Row gap={12} style={{backgroundColor: t.c.surfaceAlt, borderRadius: t.radius.lg, padding: 12}}>
      <Avatar name={payee.account_name} size={42} />
      <View style={{flex: 1}}>
        <Text variant="subhead" testID="bank-name">{payee.account_name}</Text>
        <Text variant="caption" tone="muted">{payee.bank_name}, {groupDigits(payee.account_number)}</Text>
      </View>
    </Row>
  ) : null;

  return (
    <Screen title={step === 'review' ? 'Check and send' : 'How much?'} onBack={back} scroll={step === 'review'} footer={step === 'amount' ? (
      <Button title="Continue" disabled={minor < 1_000 || short} onPress={() => {
        key.current = uuidv4();
        setStep('review');
      }} />
    ) : <Button title={`Send ${formatMinor(minor, 'ETB')}`} icon="lock" loading={busy} onPress={() => void send()} />}>
      {step === 'amount' ? (
        <View style={{flex: 1, justifyContent: 'space-between'}}>
          <View style={{gap: 8}}>
            {who}
            <AmountDisplay value={amount} currency="ETB" caption={short ? `Not enough in your wallet with the ${formatShort(fee, 'ETB')} fee`
              : wallet ? `${formatMinor(wallet.balance, 'ETB')} in your wallet` : undefined} />
          </View>
          <Keypad currency="ETB" onKey={(k: AmountKey) => setAmount(a => pressKey(a, k, 'ETB'))} />
        </View>
      ) : (
        <View style={{gap: 16}}>
          {who}
          <Card>
            <Detail label="They get" value={formatMinor(minor, 'ETB')} />
            <Divider />
            <Detail label="Fee" value={fee ? formatMinor(fee, 'ETB') : 'Free'} />
            <Divider />
            <Detail label="Leaves your wallet" value={formatMinor(minor + fee, 'ETB')} />
          </Card>
          <TextField label="Note (optional)" placeholder="What's it for?" value={note} onChangeText={setNote} maxLength={80} />
          <Text variant="caption" tone="muted">Bank transfers can't be taken back once they arrive, so check the name.</Text>
          {error ? <Banner tone="danger" title="Nothing was sent" message={error} /> : null}
        </View>
      )}
    </Screen>
  );
}
