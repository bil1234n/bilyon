import React, {useState} from 'react';
import {View} from 'react-native';
import {deviceName} from '../../auth/deviceStore';
import {formatMinor, formatShort} from '../../lib/money';
import type {OfflineWallet} from '../../offline/wallet';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Banner, Button, Chip, Row, Sheet, Text} from '../../ui/components';
import {errorText} from '../errors';

const STEPS = [200_00, 500_00, 1_000_00, 1_500_00, 2_000_00];

/** Move money from the wallet onto this phone, ready to be spent with no signal. */
export function LoadSheet({wallet, visible, atLeast = 0, onClose, onLoaded}: {wallet: OfflineWallet; visible: boolean;
  /** What the payment they're standing in front of still needs. */ atLeast?: number; onClose(): void; onLoaded(): void}):
  React.JSX.Element {
  const {me, refresh} = useApp();
  const confirm = useConfirm();
  const {currency, per_load, total, loaded} = wallet.limits;
  const elsewhere = Math.max(0, loaded - wallet.available(currency)); // on another phone, or paid but not settled yet
  const room = Math.max(0, Math.min(per_load, total - Math.max(loaded, wallet.available(currency))));
  // No wallet in this currency yet is a zero balance; not knowing (no internet) is something else.
  const balance = me ? me.accounts.find(a => a.kind === 'USER_WALLET' && a.currency === currency)?.balance ?? 0 : undefined;
  const options = STEPS.filter(s => s <= room && s >= atLeast);
  const [amount, setAmount] = useState(() => options.includes(500_00) ? 500_00 : options[0] ?? room);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const enough = balance === undefined || balance >= amount;

  async function load(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await wallet.load(amount, currency, deviceName(), confirm({title: 'Load offline money', amount, currency}));
      void refresh().catch(() => undefined);
      onLoaded();
    } catch (e) {
      if ((e as {code?: string}).code !== 'CONFIRM_CANCELLED') {
        setError(errorText(e));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet visible={visible} onClose={onClose} title="Load offline money">
      <Text tone="muted" style={{marginBottom: 18}}>
        This moves money from your wallet onto this phone, so you can pay by touch even with no internet. What you don't
        spend goes back to your wallet by itself.
      </Text>
      {options.length ? (
        <Row wrap gap={8}>
          {options.map(o => <Chip key={o} label={formatShort(o, currency)} active={o === amount} onPress={() => setAmount(o)} />)}
        </Row>
      ) : (
        <Banner title={`You already have ${formatShort(total, currency)} set aside`}
                message={elsewhere ? `${formatShort(elsewhere, currency)} of it is on another phone or still settling. It comes back to your wallet if it isn't spent.`
                  : 'That\'s the most we allow. Spend some first.'} />
      )}
      <Text variant="caption" tone="muted" style={{marginTop: 14, marginBottom: 18}}>
        {balance !== undefined ? `You have ${formatMinor(balance, currency)} in your wallet. ` : ''}
        We cap it at {formatShort(total, currency)}, so a lost phone can never cost you more than that.
      </Text>
      {error ? <View style={{marginBottom: 10}}><Banner tone="danger" title={error} /></View> : null}
      <Button title={enough ? `Load ${formatShort(amount, currency)}` : 'Not enough in your wallet'} loading={busy}
              disabled={!options.length || !enough} onPress={load} testID="load-offline" />
    </Sheet>
  );
}
