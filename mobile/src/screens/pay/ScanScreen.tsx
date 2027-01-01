/** Camera QR scanner (any Bilyon code: people, tills, checkouts, links, invoices, plans) and claiming a sent link. */
import React, {useEffect, useState} from 'react';
import {View} from 'react-native';
import type {LinkPreview} from '../../api/client';
import {parseEthQr} from '../../lib/ethqr';
import {formatMinor} from '../../lib/money';
import {parseScan, ScanTarget} from '../../lib/scan';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Banner, Button, Card, Screen, Text, TextField} from '../../ui/components';
import {Scanner} from '../../ui/Scanner';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

export function ScanScreen({navigation}: MainScreenProps<'Scan'>): React.JSX.Element {
  const [manual, setManual] = useState('');
  const [error, setError] = useState<string | null>(null);

  const go = (target: ScanTarget) => {
    // replace: "back" from the payment returns to where the user started, not to the camera
    navigation.replace(target.screen as never, target.params as never);
  };
  const handle = (value: string): boolean => {
    const target = parseScan(value);
    if (target) {
      go(target);
      return true;
    }
    const other = parseEthQr(value);
    setError(other ? `This is ${other.name || 'a shop'}'s code at another bank. Bilyon can't pay other banks' codes yet. ` +
      'Ask if they also have a Bilyon till number.'
      : "That isn't a Bilyon code. Try another one, or type the shop's 6-digit till number.");
    return false;
  };

  return (
    <Screen title="Scan to pay" subtitle="Point at any Bilyon QR code" onBack={() => navigation.goBack()}>
      <Scanner onCode={handle} />
      {error ? <View style={{marginTop: 12}}><Banner tone="warning" title={error} /></View> : null}
      <View style={{marginTop: 20}}>
        <TextField label="Or enter a till number or link" value={manual} onChangeText={v => {
          setManual(v);
          setError(null);
        }} autoCapitalize="none" autoCorrect={false} accessibilityLabel="Till number or link" />
        <Button title="Continue" kind="secondary" disabled={manual.trim().length < 6} onPress={() => handle(manual)} />
      </View>
    </Screen>
  );
}

export function ClaimScreen({navigation, route}: MainScreenProps<'Claim'>): React.JSX.Element {
  const {api, refresh} = useApp();
  const toast = useToast();
  const {id, secret} = route.params;
  const [link, setLink] = useState<LinkPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.linkPreview(id).then(setLink).catch(e => setError(errorText(e)));
  }, [api, id]);
  const active = link?.status === 'active';
  return (
    <Screen title="Money for you" onBack={() => navigation.goBack()} footer={active ? (
      <Button title={`Receive ${formatMinor(link.amount, link.currency)}`} loading={busy} onPress={async () => {
        setBusy(true);
        try {
          const r = await api.claimLink(id, secret);
          await refresh();
          toast({tone: 'success', title: `${formatMinor(r.amount, r.currency)} added to your wallet`});
          navigation.popToTop();
        } catch (e) {
          setError(errorText(e));
        } finally {
          setBusy(false);
        }
      }} />
    ) : undefined}>
      {link ? (
        <Card style={{alignItems: 'center', paddingVertical: 28}}>
          <Avatar name={link.creator?.display_name ?? 'Bilyon'} size={64} />
          <Text variant="callout" tone="muted" style={{marginTop: 12}}>
            {link.creator ? `${link.creator.display_name} sent you` : 'You were sent'}
          </Text>
          <Text variant="display" style={{marginTop: 4}} testID="claim-amount">{formatMinor(link.amount, link.currency)}</Text>
          {link.memo ? <Text variant="body" style={{marginTop: 8}}>“{link.memo}”</Text> : null}
          {!active ? <View style={{marginTop: 16, alignSelf: 'stretch'}}>
            <Banner tone="info" title={link.status === 'claimed' ? 'This link was already received'
              : 'This link is no longer active'} />
          </View> : null}
        </Card>
      ) : null}
      {error ? <View style={{marginTop: 12}}><Banner tone="danger" title={error} /></View> : null}
    </Screen>
  );
}
