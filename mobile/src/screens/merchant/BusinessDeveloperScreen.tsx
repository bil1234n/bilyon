import React, {useCallback, useEffect, useState} from 'react';
import {Share, View} from 'react-native';
import {ApiKeyItem, DeliveryItem, WebhookItem} from '../../api/client';
import {relativeTime} from '../../lib/format';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {
  Banner, Button, Card, Divider, EmptyState, ListItem, Pill, Row, Screen, Section, Sheet, Text, TextField,
} from '../../ui/components';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

/** API keys, webhooks and the delivery log: everything a developer needs to accept Bilyon on a website. */
export function BusinessDeveloperScreen({navigation}: MainScreenProps<'BusinessDeveloper'>): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const {api} = useApp();
  const [keys, setKeys] = useState<ApiKeyItem[]>([]);
  const [hooks, setHooks] = useState<WebhookItem[]>([]);
  const [deliveries, setDeliveries] = useState<DeliveryItem[]>([]);
  const [secret, setSecret] = useState<{title: string; value: string; note: string} | null>(null);
  const [adding, setAdding] = useState(false);
  const [url, setUrl] = useState('https://');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [k, w, d] = await Promise.all([api.apiKeys(), api.webhooks(), api.deliveries()]);
      setKeys(k.items.filter(x => !x.revoked));
      setHooks(w.items);
      setDeliveries(d.items.slice(0, 15));
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
    }
  }, [api, toast]);
  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>, ok?: string) => {
    try {
      await fn();
      if (ok) {
        toast({tone: 'success', title: ok});
      }
      await load();
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
    }
  };

  return (
    <Screen title="Developers" subtitle="Accept Bilyon on your website or app" onBack={() => navigation.goBack()}>
      <Banner tone="info" icon="code" title="Checkout in three calls"
              message="Start with POST /v1/checkout/initialize, send the customer to checkout_url, then check the result with GET /v1/checkout/verify/{tx_ref} or a signed webhook." />

      <Section title="API keys" action={keys.length ? 'Replace' : undefined} onAction={() => act(async () => {
        const k = await api.createApiKeys(true);
        setSecret({title: 'New secret key', value: k.secret.key ?? '', note: 'Old keys stopped working.'});
      })}>
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {keys.length === 0 ? (
            <EmptyState icon="key" title="No API keys yet" message="Your server uses one to create payments."
                        action="Create a key" onAction={() => act(async () => {
                          const k = await api.createApiKeys();
                          setSecret({title: 'Your secret key', value: k.secret.key ?? '',
                            note: 'Keep it on your server only.'});
                        })} />
          ) : keys.map((k, i) => (
            <View key={k.id}>
              {i ? <Divider /> : null}
              <ListItem title={k.kind === 'secret' ? 'Secret key' : 'Publishable key'}
                        subtitle={`${k.prefix}…${k.last4}, ${k.last_used_at ? `used ${relativeTime(k.last_used_at)}`
                          : 'never used'}`}
                        right={<Button title="Revoke" kind="ghost" size="md"
                                       onPress={() => act(() => api.revokeApiKey(k.id), 'Key revoked')} />} />
            </View>
          ))}
        </Card>
      </Section>

      <Section title="Webhooks" action="Add" onAction={() => setAdding(true)}>
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {hooks.length === 0 ? (
            <EmptyState icon="webhook" title="No webhooks"
                        message="Get a signed POST the moment a payment succeeds, fails or is refunded." />
          ) : hooks.map((h, i) => (
            <View key={h.id}>
              {i ? <Divider /> : null}
              <ListItem title={h.url.replace(/^https?:\/\//, '')} subtitle={h.events.length ? h.events.join(', ')
                : 'All events'}
                        right={(
                          <Row gap={4}>
                            <Button title="Test" kind="ghost" size="md" onPress={() => act(async () => {
                              const d = await api.testWebhook(h.id);
                              toast({tone: d.status === 'succeeded' ? 'success' : 'danger',
                                title: d.status === 'succeeded' ? `Delivered (HTTP ${d.last_status_code})`
                                  : `Failed: ${d.last_error ?? 'no response'}`});
                            })} />
                            <Button title="Delete" kind="ghost" size="md"
                                    onPress={() => act(() => api.deleteWebhook(h.id), 'Webhook deleted')} />
                          </Row>
                        )} />
            </View>
          ))}
        </Card>
      </Section>

      <Section title="Recent deliveries">
        {deliveries.length === 0 ? <Text variant="callout" tone="muted">Nothing sent yet.</Text> : (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {deliveries.map((d, i) => (
              <View key={d.id}>
                {i ? <Divider /> : null}
                <ListItem title={d.event_type}
                          subtitle={`${d.kind === 'callback' ? 'callback' : 'webhook'}, ${d.attempts} attempt${
                            d.attempts === 1 ? '' : 's'}${d.last_status_code ? `, HTTP ${d.last_status_code}` : ''}`}
                          right={(
                            <Row gap={6}>
                              <Pill label={d.status} tone={d.status === 'succeeded' ? 'success'
                                : d.status === 'failed' ? 'danger' : 'warning'} />
                              {d.status !== 'succeeded' ? (
                                <Button title="Retry" kind="ghost" size="md"
                                        onPress={() => act(() => api.retryDelivery(d.id))} />
                              ) : null}
                            </Row>
                          )} />
              </View>
            ))}
          </Card>
        )}
      </Section>

      <Sheet visible={adding} onClose={() => setAdding(false)} title="Add webhook">
        <TextField label="Endpoint URL" value={url} onChangeText={setUrl} autoCapitalize="none" autoCorrect={false}
                   keyboardType="url" placeholder="https://shop.example/bilyon/webhook" accessibilityLabel="Webhook URL" />
        <Text variant="caption" tone="muted" style={{marginBottom: 14}}>
          Each request carries a Bilyon-Signature header (HMAC-SHA256 with a timestamp). Failed deliveries retry for
          up to 2 days.
        </Text>
        <Button title="Add endpoint" loading={busy} disabled={!/^https?:\/\/.+\..+/.test(url)} onPress={async () => {
          setBusy(true);
          try {
            const h = await api.addWebhook(url.trim());
            setAdding(false);
            setUrl('https://');
            setSecret({title: 'Signing secret', value: h.secret ?? '', note: 'Use it to verify Bilyon-Signature.'});
            await load();
          } catch (e) {
            toast({tone: 'danger', title: errorText(e)});
          } finally {
            setBusy(false);
          }
        }} />
      </Sheet>

      <Sheet visible={!!secret} onClose={() => setSecret(null)} title={secret?.title}>
        <Banner tone="warning" title="Copy it now. You won't see it again." message={secret?.note} />
        <View style={{backgroundColor: t.c.surfaceAlt, borderRadius: 14, padding: 14, marginVertical: 14}}>
          <Text variant="mono" selectable testID="revealed-secret">{secret?.value}</Text>
        </View>
        <Button title="Share securely" icon="share" kind="secondary"
                onPress={() => secret && Share.share({message: secret.value})} />
      </Sheet>
    </Screen>
  );
}
