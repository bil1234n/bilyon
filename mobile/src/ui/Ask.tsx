/**
 * A yes-or-no question that slides up, in the app's own words. The phone's system alerts look different on every phone
 * and don't exist in a browser.
 *
 *   const ask = useAsk();
 *   if (await ask({title: 'Sign out?', yes: 'Sign out', danger: true})) { ... }
 */
import React, {createContext, useCallback, useContext, useRef, useState} from 'react';
import {View} from 'react-native';
import {Button, Sheet, Text} from './components';

export interface Question {
  title: string;
  message?: string;
  yes: string;
  no?: string;
  danger?: boolean;
}

const Ctx = createContext<(q: Question) => Promise<boolean>>(() => Promise.resolve(false));

export function AskProvider({children}: {children: React.ReactNode}): React.JSX.Element {
  const [question, setQuestion] = useState<Question | null>(null);
  const [open, setOpen] = useState(false);
  const answer = useRef<((yes: boolean) => void) | null>(null);

  const ask = useCallback((q: Question): Promise<boolean> => {
    answer.current?.(false); // a second question answers the first one with no
    setQuestion(q);
    setOpen(true);
    return new Promise(resolve => {
      answer.current = resolve;
    });
  }, []);
  const close = (yes: boolean): void => {
    setOpen(false);
    answer.current?.(yes);
    answer.current = null;
  };

  return (
    <Ctx.Provider value={ask}>
      {children}
      <Sheet visible={open} onClose={() => close(false)} title={question?.title}>
        {question?.message ? <Text variant="body" tone="muted">{question.message}</Text> : null}
        <View style={{gap: 10, marginTop: 20}}>
          <Button title={question?.yes ?? ''} kind={question?.danger ? 'danger' : 'primary'} onPress={() => close(true)} testID="ask-yes" />
          <Button title={question?.no ?? 'Cancel'} kind="ghost" onPress={() => close(false)} testID="ask-no" />
        </View>
      </Sheet>
    </Ctx.Provider>
  );
}

export const useAsk = (): ((q: Question) => Promise<boolean>) => useContext(Ctx);
