import React, {useState} from 'react';
import {Share, View} from 'react-native';
import {config} from '../../config';
import {parseMajor, formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {uuidv4} from '../../lib/bytes';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Banner, Button, Card, Row, Screen, Section, Segmented, Text, TextField} from '../../ui/components';
import {QRCode} from '../../ui/QRCode';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';

/** Get paid: a scannable code for your handle, or a one-time self-destructing payment link with money in it. */
export function ReceiveScreen({navigation}: MainScreenProps<'Receive'>): React.JSX.Element {
  const t = useTheme();
  const {api, session, me, refresh} = useApp();
  const confirm = useConfirm();
  const [mode, setMode] = useState<'code' | 'link'>('code');
  const [amount, setAmount] = useState('');
  const [memo, setMemo] = useState('');
  const [link, setLink] = useState<{url: string; amount: number; expires: string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const handle = session?.user.handle ?? '';
  const payUrl = `bilyon://pay/@${handle}`;

  async function createLink(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const minor = parseMajor(amount, config.defaultCurrency);
      const key = uuidv4();
      const l = await api.withStepUp(confirm({title: 'Fund payment link', amount: minor, currency: config.defaultCurrency}),
        tok => api.createLink(minor, config.defaultCurrency, 24 * 3600, memo, key, tok));
      setLink({url: l.url, amount: minor, expires: l.expires_at});
      void refresh();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen title="Receive & share" onBack={() => navigation.goBack()}>
      <Segmented<'code' | 'link'> value={mode} onChange={setMode} options={[{value: 'code', label: 'My code'},
        {value: 'link', label: 'Pay link'}]} />
      {mode === 'code' ? (
        <>
          <Card style={{alignItems: 'center', marginTop: 20, paddingVertical: 28}}>
            <View style={{padding: 14, backgroundColor: '#FFFFFF', borderRadius: 20}}>
              <QRCode value={payUrl} size={210} />
            </View>
            <Text variant="headline" style={{marginTop: 18}}>{me?.user.display_name}</Text>
            <Text variant="callout" tone="muted">@{handle}</Text>
          </Card>
          <Text variant="callout" tone="muted" center style={{marginTop: 14}}>
            Anyone with Bilyon can scan this to pay you, in any currency.
          </Text>
          <Button title="Share my Bilyon name" icon="share" kind="secondary" style={{marginTop: 20}}
                  onPress={() => Share.share({message: `Pay me on Bilyon: @${handle} ${payUrl}`})} />
        </>
      ) : (
        <Section title="Send money with a link" style={{marginTop: 20}}>
          <Text variant="callout" tone="muted" style={{marginBottom: 14}}>
            The money is set aside now. The first person to open the link gets it, then the link self-destructs.
            Unclaimed links refund after 24 hours.
          </Text>
          {link ? (
            <Card>
              <Text variant="overline" tone="faint">Link ready</Text>
              <Text variant="title" style={{marginTop: 6}}>{formatMinor(link.amount, config.defaultCurrency)}</Text>
              <Text variant="mono" selectable numberOfLines={2} style={{marginTop: 10, color: t.c.textMuted}}>{link.url}</Text>
              <Row gap={10} style={{marginTop: 16}}>
                <Button title="Share link" icon="share" size="md" style={{flex: 1}}
                        onPress={() => Share.share({message: `Here's ${formatMinor(link.amount, config.defaultCurrency)} on Bilyon: ${link.url}`})} />
                <Button title="New link" kind="ghost" size="md" style={{flex: 1}} onPress={() => {
                  setLink(null);
                  setAmount('');
                }} />
              </Row>
              <Banner tone="warning" icon="lock" title="Share it privately"
                      message="Anyone who has this link can claim the money." />
            </Card>
          ) : (
            <>
              <TextField label="Amount (birr)" placeholder="0.00" keyboardType="decimal-pad" value={amount}
                         onChangeText={setAmount} />
              <TextField label="Note" placeholder="Happy birthday!" value={memo} onChangeText={setMemo} />
              <Button title="Create link" icon="link" loading={busy} disabled={!amount} onPress={createLink} />
            </>
          )}
          {error ? <Banner tone="danger" title="Couldn't create the link" message={error} /> : null}
        </Section>
      )}
    </Screen>
  );
}
