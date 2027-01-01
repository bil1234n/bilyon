import React, {useEffect, useMemo, useState} from 'react';
import {Pressable, View} from 'react-native';
import {formatMinor} from '../lib/money';
import {MiniAppHost, MiniAppManifest} from '../miniapp/host';
import {transportPair, Transport} from '../miniapp/protocol';
import {BilyonSDK, createBilyonSDK} from '../miniapp/sdk';
import type {MainScreenProps} from '../navigation/types';
import {useApp} from '../state/AppContext';
import {useConfirm} from '../state/ConfirmContext';
import {Avatar, Banner, Button, Card, Divider, ListItem, Row, Screen, Text} from '../ui/components';
import {Icon} from '../ui/Icon';
import {useTheme} from '../ui/theme';
import {errorText} from './errors';

const COFFEE: MiniAppManifest = {id: 'demo-coffee', name: 'Kaldi\'s Coffee', scopes: ['profile.handle', 'payments.request']};
/** What each permission means to the person giving it. */
const MEANS: Record<string, string> = {
  'profile.handle': 'Sees your @name, nothing else about you',
  'payments.request': 'Can ask you to pay. You confirm every payment.',
};

/**
 * The wallet's side of a mini-app: a shop that lives inside Bilyon. It can only do what its permissions say, and only ask
 * for payments its own server has signed. This one is a demo that runs in the app itself; a partner's runs in a sandboxed
 * web view and talks over the same protocol.
 */
export function MiniAppsScreen({navigation}: MainScreenProps<'MiniApps'>): React.JSX.Element {
  const t = useTheme();
  const {api, hardware, session, refresh} = useApp();
  const confirm = useConfirm();
  const [guest, wallet] = useMemo<[Transport, Transport]>(() => transportPair(), []);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) {
      return;
    }
    const host = new MiniAppHost(wallet, COFFEE, {
      getHandle: async () => session?.user.handle ?? '',
      approvePayment: async id => {
        const intent = await api.miniAppIntent(id); // who and how much come from our server, never from the mini-app
        await api.withStepUp(confirm({title: `Pay ${intent.app_name}`, subtitle: intent.memo, avatar: intent.app_name,
          amount: intent.amount, currency: intent.currency}), token => api.approveMiniAppIntent(id, token));
        hardware.haptics.play('success');
        void refresh();
      },
      close: () => setOpen(false),
    });
    return () => host.dispose();
  }, [open, wallet, api, hardware, session, refresh, confirm]);

  if (open) {
    return (
      <Screen title={COFFEE.name} subtitle="Order ahead" onBack={() => setOpen(false)}>
        <CoffeeShop transport={guest} order={item => api.demoOrder(item)} />
      </Screen>
    );
  }
  return (
    <Screen title="Mini-apps" subtitle="Shops that live inside Bilyon" onBack={() => navigation.goBack()}>
      <Card>
        <Row gap={14}>
          <Avatar name={COFFEE.name} size={52} />
          <View style={{flex: 1}}>
            <Text variant="headline">{COFFEE.name}</Text>
            <Text variant="callout" tone="muted">Order on the way, skip the queue</Text>
          </View>
        </Row>
        <View style={{gap: 8, marginTop: 16, marginBottom: 18}}>
          {COFFEE.scopes.map(s => (
            <Row key={s} gap={10}>
              <Icon name="check" size={17} color={t.c.success} />
              <Text variant="callout" tone="muted" style={{flex: 1}}>{MEANS[s] ?? s}</Text>
            </Row>
          ))}
        </View>
        <Button title="Open" onPress={() => setOpen(true)} testID="open-coffee" />
      </Card>
    </Screen>
  );
}

const MENU = [{id: 'macchiato', name: 'Macchiato', price: 35_00}, {id: 'buna', name: 'Buna', price: 25_00},
  {id: 'spris', name: 'Spris', price: 60_00}, {id: 'shai', name: 'Shai', price: 15_00}];

/** The shop's side: what a partner writes with the SDK. `order` is a call to the shop's own server, which signs the price. */
function CoffeeShop({transport, order}: {transport: Transport; order(item: string): Promise<{intent_id: string}>}):
  React.JSX.Element {
  const t = useTheme();
  const sdk = useMemo<BilyonSDK>(() => createBilyonSDK(transport), [transport]);
  const [who, setWho] = useState<string | null>(null);
  const [paying, setPaying] = useState<string | null>(null);
  const [ready, setReady] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    sdk.getHandle().then(r => setWho(r.handle)).catch(() => undefined);
    return () => sdk.dispose();
  }, [sdk]);

  async function buy(item: (typeof MENU)[number]): Promise<void> {
    setPaying(item.id);
    setError(null);
    setReady(null);
    try {
      const {intent_id} = await order(item.id);
      await sdk.requestPayment({intentId: intent_id});
      setReady(item.name);
    } catch (e) {
      setError(['CONFIRM_CANCELLED', 'USER_REJECTED'].includes((e as {code?: string}).code ?? '') ? null : errorText(e));
    } finally {
      setPaying(null);
    }
  }

  return (
    <View>
      <Text variant="title" style={{marginBottom: 14}}>{who ? `Selam, @${who}. What can we get you?` : 'What can we get you?'}</Text>
      {ready ? <Banner tone="success" icon="check" title={`Your ${ready} is paid`} message="It's ready in about five minutes." /> : null}
      {error ? <Banner tone="danger" title={error} /> : null}
      <Card padded={false} style={{paddingHorizontal: 16, marginTop: 6}}>
        {MENU.map((m, i) => (
          <View key={m.id}>
            {i ? <Divider /> : null}
            <ListItem title={m.name} subtitle={formatMinor(m.price, 'ETB')} right={(
              <Pressable accessibilityRole="button" accessibilityLabel={`Order ${m.name}`} disabled={!!paying} onPress={() => void buy(m)}
                         style={({pressed}) => ({height: 40, paddingHorizontal: 18, borderRadius: 20, justifyContent: 'center',
                           backgroundColor: pressed ? t.c.primaryPressed : t.c.primary, opacity: paying && paying !== m.id ? 0.5 : 1})}>
                <Text variant="callout" color={t.c.onPrimary} style={{fontFamily: t.face.semibold}}>{paying === m.id ? 'Ordering…' : 'Order'}</Text>
              </Pressable>
            )} />
          </View>
        ))}
      </Card>
    </View>
  );
}
