import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Conversation, Message } from '@/features/conversations/queries'
import { CHAT_ID, chatPath, conversation, FakeChat, message, reply, source } from '@/test/chat'
import { heading, openAs } from '@/test/customer'
import { dialog, field, fill, isClosed, press, send } from '@/test/dialog'
import { setWide } from '@/test/screen'
import { answerGet, answerPatch, answerPost, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

let chat: FakeChat

async function show(
  change: Partial<Conversation> = {},
  messages: Message[] = [],
  roles: Parameters<typeof openAs>[1] = { roles: ['admin'], accounts: [] },
) {
  chat = new FakeChat(change, messages)
  const view = openAs(chatPath(chat.now.area), { ...roles, chat: true })
  // Beside the list, it is not the main heading.
  await screen.findByRole('heading', { name: chat.now.title })
  await loaded()
  return view
}

const loaded = () => screen.findByRole('region', { name: 'Messages' })
const log = () => within(screen.getByRole('region', { name: 'Messages' }))
const box = () => screen.findByRole('textbox', { name: 'Your message' })
const news = () => screen.getByRole('status', { name: 'News in this chat' })
const sendButton = () => screen.getByRole('button', { name: /^Send/ })
const onServer = (change: () => void) => act(async () => change())

async function write(text: string) {
  await userEvent.type(await box(), text)
  await userEvent.click(sendButton())
}

describe('sending a message', () => {
  it('shows the message, the growing answer, what was looked up, and the end', async () => {
    await show()
    await log().findByText(/There are no messages yet/)

    await write('How many are open?')

    await waitFor(async () => expect(await box()).toHaveValue(''))
    expect(await log().findByText('How many are open?')).toBeInTheDocument()
    expect(await screen.findByText('The assistant is writing…', { selector: 'p:not([role])' }))
    await onServer(() => {
      chat.say('There are ')
      chat.last.event('tool_call_started', {
        tool_call_id: 't1',
        tool_name: 'get_operational_summary',
      })
    })
    expect(await log().findByText('There are')).toBeInTheDocument()
    expect(log().getByText('Looking up the current numbers…')).toBeInTheDocument()
    await onServer(() => {
      chat.last.event('tool_result', { tool_call_id: 't1', status: 'succeeded' })
      chat.say('3 open complaints.')
    })
    expect(await log().findByText('There are 3 open complaints.')).toBeInTheDocument()
    expect(log().getByText('Looked up the current numbers')).toBeInTheDocument()

    await onServer(() => chat.end())

    await waitFor(() => expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull())
    expect(log().getAllByText('There are 3 open complaints.')).toHaveLength(1)
    expect(log().getAllByText('How many are open?')).toHaveLength(1)
    expect(chat.keys).toHaveLength(1)
  })

  it('tells a screen reader the finished answer once, and not its pieces', async () => {
    await show()
    const said: string[] = []
    const observer = new MutationObserver(() => said.push(news().textContent!))
    await write('Hi')
    observer.observe(news(), { childList: true, characterData: true, subtree: true })
    for (const piece of ['One ', 'two ', 'three.']) await onServer(() => chat.say(piece))
    await log().findByText('One two three.')
    expect(news()).toHaveTextContent('The assistant is writing…')

    await onServer(() => chat.end())

    await waitFor(() => expect(news()).toHaveTextContent('One two three.'))
    await waitFor(() => expect(sendButton()).toHaveTextContent('Send'))
    observer.disconnect()
    expect(said.filter((text) => text.includes('One'))).toEqual(['One two three.'])
    // No other part of the chat speaks for itself.
    expect(log().queryByRole('status')).toBeNull()
  })

  it('shows a message as sent only when the server has it', async () => {
    await show()
    let answerNow: (response: Response) => void = () => {}
    chat.refusals = [() => new Promise<Response>((resolve) => (answerNow = resolve))]

    await write('On its way')

    await screen.findByRole('button', { name: 'Sending…' })
    expect(log().queryByText('On its way')).toBeNull()
    expect(await box()).toHaveValue('On its way')
    expect(await box()).toHaveAttribute('readonly')
    await onServer(() => {
      const { message_id } = chat.add(message({ content: 'On its way' }))
      answerNow(chat.begin(message_id).connect())
    })
    expect(await log().findByText('On its way')).toBeInTheDocument()
    expect(await box()).toHaveValue('')
  })

  it('lets the person write on while the answer comes, but not send', async () => {
    await show()
    await write('First')
    await log().findByText('First')
    await waitFor(async () => expect(await box()).toHaveValue(''))

    await userEvent.type(await box(), 'Second')
    await userEvent.click(sendButton())
    expect(sendButton()).toHaveAttribute('aria-disabled', 'true')
    expect(chat.keys).toHaveLength(1)

    await onServer(() => chat.end())
    await waitFor(() => expect(sendButton()).toHaveAttribute('aria-disabled', 'false'))
    expect(await box()).toHaveValue('Second')
    await userEvent.click(sendButton())
    await log().findByText('Second')
    expect(new Set(chat.keys).size).toBe(2)
  })

  it('sends with Enter where there is a keyboard, and not while a line is added', async () => {
    setWide(true)
    await show()
    await userEvent.type(await box(), 'One{Shift>}{Enter}{/Shift}two')
    expect(await box()).toHaveValue('One\ntwo')

    await userEvent.type(await box(), '{Enter}')

    await waitFor(() => expect(chat.messages[0]?.content).toBe('One\ntwo'))
  })

  it('makes a new line with Enter on a phone', async () => {
    await show()
    await userEvent.type(await box(), 'One{Enter}two')

    expect(await box()).toHaveValue('One\ntwo')
    expect(chat.keys).toHaveLength(0)
  })

  it('does not send nothing, and says when a text is too long', async () => {
    await show()
    await userEvent.type(await box(), '  ')
    await userEvent.click(sendButton())
    await userEvent.clear(await box())
    await userEvent.click(await box())
    await userEvent.paste('x'.repeat(4001))

    expect(screen.getByText(/Use at most 4000 characters. You have 4001/)).toBeInTheDocument()
    expect(await box()).toBeInvalid()
    expect(await box()).toHaveValue('x'.repeat(4001))
    await userEvent.click(sendButton())
    expect(chat.keys).toHaveLength(0)
  })
})

describe('when a message is not accepted', () => {
  it.each([
    ['RATE_LIMITED', 429, 'Too many messages in one hour.'],
    ['CHAT_UNAVAILABLE', 503, 'The chat is not available now. Try again later.'],
    ['VALIDATION_ERROR', 422, 'This text has a character that is not allowed.'],
  ])('keeps the text after %s', async (code, status, text) => {
    await show()
    chat.refusals = [() => refusal(status, code, {}, text)]

    await write('Important text')

    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(await box()).toHaveValue('Important text')
    await userEvent.click(sendButton())
    expect(await log().findByText('Important text')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('uses the same key again while nobody knows whether it arrived', async () => {
    await show()
    const broken = () => Response.error()
    // It tries by itself first. All three and the one of the person have the same key.
    chat.refusals = [broken, broken, broken]
    await write('Hello?')

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached')
    expect(await box()).toHaveValue('Hello?')
    await userEvent.click(sendButton())

    await log().findByText('Hello?')
    expect(chat.keys).toHaveLength(4)
    expect(new Set(chat.keys).size).toBe(1)
    expect(chat.messages).toHaveLength(1)
  })

  it('follows the answer that another tab has started, and keeps the text', async () => {
    await show()
    await box()
    chat.refusals = [
      () => {
        const { message_id } = chat.add(message({ content: 'From the other tab' }))
        chat.begin(message_id)
        chat.say('For the other tab')
        return refusal(409, 'RUN_IN_PROGRESS', { run_id: 'run-1' }, 'Wait until it is finished.')
      },
    ]

    await write('From this tab')

    expect(await log().findByText('From the other tab')).toBeInTheDocument()
    expect(await log().findByText('For the other tab')).toBeInTheDocument()
    expect(await box()).toHaveValue('From this tab')
    await onServer(() => chat.end())
    await waitFor(() => expect(sendButton()).toHaveAttribute('aria-disabled', 'false'))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(log().getAllByText('For the other tab')).toHaveLength(1)
  })
})

describe('a broken connection', () => {
  it('goes on where it was, without lost or doubled text', async () => {
    await show()
    await write('Hi')
    await onServer(() => chat.say('One '))
    await log().findByText('One')

    await onServer(() => {
      chat.last.breakConnections()
      chat.say('two ')
    })
    expect(
      (await screen.findAllByText('The connection was lost. Connecting again…')).length,
    ).toBeGreaterThan(0)
    expect(log().getByText('One')).toBeInTheDocument()

    expect(await log().findByText('One two')).toBeInTheDocument()
    expect(chat.resumed).toEqual(['2'])
    await onServer(() => {
      chat.say('three.')
      chat.end()
    })
    expect(await log().findByText('One two three.')).toBeInTheDocument()
    expect(log().getAllByText(/One/)).toHaveLength(1)
  })

  it('comes back with a button after it gave up', async () => {
    await show()
    await write('Hi')
    await onServer(() => chat.say('One '))
    await log().findByText('One')
    chat.isCutOff = true
    await onServer(() => chat.last.breakConnections())

    const again = await screen.findByRole('button', { name: 'Connect again' }, { timeout: 18_000 })
    expect(log().getByText('One')).toBeInTheDocument()
    chat.isCutOff = false
    chat.say('two.')
    await userEvent.click(again)

    expect(await log().findByText('One two.')).toBeInTheDocument()
  }, 30_000)

  it('follows a running answer from its beginning after the page was loaded again', async () => {
    chat = new FakeChat({}, [])
    const { message_id } = chat.add(message({ content: 'Asked before' }))
    chat.begin(message_id)
    chat.say('Written before. ')
    openAs(chatPath('admin'), { roles: ['admin'], accounts: [], chat: true })

    await loaded()
    expect(await log().findByText('Written before.')).toBeInTheDocument()
    expect(log().getAllByText('Asked before')).toHaveLength(1)
    await onServer(() => {
      chat.say('And now.')
      chat.end()
    })
    expect(await log().findByText('Written before. And now.')).toBeInTheDocument()
  })
})

describe('stopping and trying again', () => {
  it('stops the answer and keeps what was written', async () => {
    await show()
    await write('Hi')
    await onServer(() => chat.say('Only a part'))
    await log().findByText('Only a part')

    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }))

    expect(await log().findByText('You stopped this answer.')).toBeInTheDocument()
    expect(log().getAllByText('Only a part')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('tries a failed answer again, and keeps the first one', async () => {
    await show()
    await write('Hi')
    await onServer(() => {
      chat.say('Broken')
      chat.end('failed')
    })
    expect(await log().findByText('This answer could not be finished.')).toBeInTheDocument()
    expect(news()).toHaveTextContent('Broken This answer could not be finished.')

    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(chat.runs).toHaveLength(2))
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
    await onServer(() => {
      chat.say('Now it works.')
      chat.end()
    })

    expect(await log().findByText('Now it works.')).toBeInTheDocument()
    expect(log().getAllByText('Hi')).toHaveLength(1)
    expect(log().getByText('Broken')).toBeInTheDocument()
    expect(chat.keys[0]).not.toBe(chat.keys[1])
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull())
  })

  it.each([
    [null, 'Report a problem with the form', '/customer/complaints/new'],
    ['c-1', 'Open the complaint', '/customer/complaints/c-1'],
  ])('shows a way without the assistant (%s)', async (linked_complaint_id, name, path) => {
    const customer = { roles: ['customer' as const] }
    await show({ area: 'customer', linked_complaint_id }, [], customer)
    await write('Hi')
    await onServer(() => chat.end('failed', 'ASSISTANT_UNAVAILABLE'))

    const text = 'The assistant is not available right now. Your message is saved.'
    expect(await log().findByText(text)).toBeInTheDocument()
    expect(news()).toHaveTextContent(text)
    expect(await log().findByRole('link', { name })).toHaveAttribute('href', path)
    expect(log().getByText('Hi')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('says why it cannot be tried again', async () => {
    await show({}, [message(), reply({ outcome: 'failed' })])
    chat.begin('m-old')
    chat.end('failed')
    chat.refusals = [() => refusal(429, 'RATE_LIMITED', {}, 'Too many messages in one hour.')]
    await screen.findByRole('button', { name: 'Try again' }, { timeout: 15_000 })

    await press('Try again')

    expect(await screen.findByRole('alert')).toHaveTextContent('Too many messages in one hour.')
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  }, 30_000)
})

describe('the history', () => {
  it('loads earlier messages above, in their order', async () => {
    const many = Array.from({ length: 30 }, (_, number) =>
      message({ message_id: `m${number}`, content: `Message ${number}.` }),
    )
    await show({}, many)
    await log().findByText('Message 29.')
    expect(log().queryByText('Message 4.')).toBeNull()

    await press('Load earlier')

    await log().findByText('Message 0.')
    const shown = log().getAllByText(/^Message \d+\.$/)
    expect(shown.map((one) => one.textContent)).toEqual(many.map(({ content }) => content))
    expect(screen.queryByRole('button', { name: 'Load earlier' })).toBeNull()
    expect(log().getByText('This is the beginning of the conversation.')).toHaveFocus()
  })

  it('keeps line breaks, and shows no HTML', async () => {
    await show({}, [message({ content: 'One\n<b>two</b>' })])

    const text = await log().findByText(/One/)
    expect(text.textContent).toBe('One\n<b>two</b>')
    expect(text).toHaveClass('whitespace-pre-wrap')
  })

  it('says how each old answer ended', async () => {
    await show({}, [
      message(),
      reply({
        content: '',
        outcome: 'interrupted',
        tool_calls: [
          { tool_call_id: 't1', tool_name: 'get_complaint_details', status: 'failed' },
          { tool_call_id: 't2', tool_name: 'from_a_later_version', status: 'succeeded' },
          { tool_call_id: 't3', tool_name: 'get_customer_assets', status: 'succeeded' },
          { tool_call_id: 't4', tool_name: 'check_similar_complaints', status: 'succeeded' },
        ],
      }),
    ])

    expect(await log().findByText('This answer was interrupted.')).toBeInTheDocument()
    expect(log().getByText('Could not look up the complaint')).toBeInTheDocument()
    expect(log().getByText('One step was done')).toBeInTheDocument()
    expect(log().getByText('Looked up your equipment')).toBeInTheDocument()
    expect(log().getByText('Looked up similar complaints')).toBeInTheDocument()
    expect(news()).toBeEmptyDOMElement()
  })
})

describe('the sources of an answer', () => {
  const amir = { roles: ['technician'], accounts: [] } satisfies Parameters<typeof show>[2]

  it('names them while it is written, and links them when it is saved', async () => {
    await show({ area: 'technician' }, [], amir)
    await write('What is E7?')
    await onServer(() => {
      chat.say('Check the valve.')
      const { title, version, page_start, page_end } = source()
      chat.last.event('sources', {
        message_id: chat.last.run.message_id,
        sources: [{ title, version, page_start, page_end }],
      })
    })
    const sources = () => within(log().getByRole('list', { name: 'Sources' }))
    await waitFor(() => expect(sources().getByText('Pump P-1, Rev. A, pages 7 to 8')).toBeVisible())
    expect(sources().queryByRole('link')).toBeNull()

    await onServer(() => chat.end('completed', undefined, [source()]))

    expect(
      await log().findByRole('link', { name: 'Pump P-1, Rev. A, pages 7 to 8' }),
    ).toHaveAttribute('href', '/technician/knowledge/d1/versions/v1/original?page=7')
  })

  it('says of an old answer what was replaced or withdrawn since then', async () => {
    const gone = { document_id: null, version_id: null }
    await show(
      { area: 'technician' },
      [
        reply({
          sources: [
            source({ title: 'Old', state: 'replaced', version_id: 'v2' }),
            source({ title: 'Older', state: 'replaced', ...gone }),
            source({ title: 'Wrong', state: 'withdrawn', ...gone }),
          ],
        }),
      ],
      amir,
    )

    const [old, older, wrong] = within(log().getByRole('list', { name: 'Sources' })).getAllByRole(
      'listitem',
    )
    expect(within(old!).getByRole('link', { name: 'There is a newer version' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/technician\/knowledge\/d1\/versions\/v2\/original/),
    )
    expect(older).toHaveTextContent('Older, Rev. A, pages 7 to 8. It was replaced.')
    expect(wrong).toHaveTextContent('Wrong, Rev. A, pages 7 to 8 Withdrawn, do not use.')
    expect(within(wrong!).queryByRole('link')).toBeNull()
  })

  it('says when an answer names none, but only if there were documents', async () => {
    await show({}, [
      reply({ message_id: 'm1', content: 'Hello.' }),
      reply({ message_id: 'm2', content: 'It is the valve.', sources: [] }),
    ])
    expect(log().getAllByText('This answer names no source.')).toHaveLength(1)
  })
})

describe('renaming', () => {
  const rename = async (name: string) => {
    await press('Rename')
    await fill('Name', name)
    await send('Save')
  }

  it('saves a name, and an empty one brings the automatic name back', async () => {
    await show({ title: 'Pump' })
    const sent = answerPatch(`/conversations/${CHAT_ID}`, ({ body }) => {
      chat.now = conversation({ title: (body.title as string) ?? 'New chat', version: 2 })
      return Response.json(chat.now)
    })

    await rename('  Cellar  ')
    await heading('Cellar')
    expect(document.title).toBe('Cellar – FieldOps AI')
    await isClosed()
    await rename('')
    await heading('New chat')

    expect(sent.map(({ body }) => body)).toEqual([
      { title: 'Cellar', expected_version: 1 },
      { title: null, expected_version: 2 },
    ])
  })

  it('says after a conflict what is saved now, and keeps what was typed', async () => {
    await show({ title: 'Pump' })
    const sent = answerPatch(`/conversations/${CHAT_ID}`, ({ body }) => {
      if (body.expected_version === 1) {
        chat.now = conversation({ title: 'From the phone', version: 2 })
        return refusal(409, 'STALE_VERSION', { current_version: 2 })
      }
      chat.now = conversation({ title: body.title as string, version: 3 })
      return Response.json(chat.now)
    })

    await rename('Mine')

    expect(await dialog().findByText('Name: From the phone')).toBeInTheDocument()
    expect(dialog().getByRole('alert')).toHaveTextContent('Someone else changed this')
    expect(field('Name')).toHaveValue('Mine')
    await send('Save')
    await heading('Mine')
    expect(sent.at(-1)?.body).toEqual({ title: 'Mine', expected_version: 2 })
  })

  it('refuses a name that is too long', async () => {
    await show()
    await rename('x'.repeat(101))

    expect(await dialog().findByText(/Use at most 100 characters/)).toBeInTheDocument()
  })
})

describe('what the chat is about', () => {
  it.each([
    ['admin', 'Open complaint FO-7', '/admin/complaints/c1'],
    ['customer', 'Open complaint FO-7', '/customer/complaints/c1'],
  ] as const)('links the complaint for the role %s', async (area, name, to) => {
    const about = { linked_complaint_id: 'c1', linked_complaint_reference: 'FO-7' }
    await show({ area, title: 'Complaint FO-7', scope: 'complaint', ...about }, [], {
      roles: [area],
    })

    expect(await screen.findByRole('link', { name })).toHaveAttribute('href', to)
  })

  const JOB = {
    area: 'technician',
    scope: 'work_order',
    title: 'Job WO-3',
    linked_work_order_id: 'w1',
    linked_work_order_reference: 'WO-3',
  } as const

  it('links the job for its technician', async () => {
    await show(JOB, [], { roles: ['technician'], accounts: [] })

    expect(await screen.findByRole('link', { name: 'Open job WO-3' })).toHaveAttribute(
      'href',
      '/technician/jobs/w1',
    )
  })

  it('can only be read after the job was taken away, and keeps the typed text', async () => {
    await show(JOB, [message()], { roles: ['technician'], accounts: [] })
    await userEvent.type(await box(), 'Not sent yet')
    chat.refusals = [
      () => {
        chat.now = { ...chat.now, allowed_actions: [] }
        return refusal(409, 'CONVERSATION_READ_ONLY')
      },
    ]
    await userEvent.click(sendButton())

    expect(await screen.findByText(/You can read this chat, but not write/)).toBeInTheDocument()
    expect(log().getByText('An old question.')).toBeInTheDocument()
    expect(screen.getByLabelText(/Your text was not sent/)).toHaveValue('Not sent yet')
    expect(screen.getByText('About job WO-3')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /WO-3/ })).toBeNull()
    for (const name of [/^Send/, 'Rename']) {
      expect(screen.queryByRole('button', { name })).toBeNull()
    }
  })
})

describe('opening and leaving', () => {
  it('keeps the text while the person looks at another page', async () => {
    await show()
    await userEvent.type(await box(), 'Half a thought')
    await userEvent.click(screen.getByRole('link', { name: 'Back to Assistant' }))
    await userEvent.click(await screen.findByRole('link', { name: 'New chat' }))

    expect(await box()).toHaveValue('Half a thought')
    expect(sessionStorage.getItem('fieldops.choice')).not.toContain('Half')
    expect(localStorage).toHaveLength(0)
  })

  it('hides the navigation at the bottom of a phone, and moves the focus to the chat', async () => {
    await show()
    expect(screen.getByRole('navigation', { name: 'Main' })).toHaveClass('max-md:hidden')
    await userEvent.click(screen.getByRole('link', { name: 'Back to Assistant' }))
    await heading('Assistant')
    expect(screen.getByRole('navigation', { name: 'Main' })).not.toHaveClass('max-md:hidden')

    await userEvent.click(await screen.findByRole('link', { name: 'New chat' }))

    await heading('New chat')
    expect(screen.getByRole('region', { name: 'New chat' })).toHaveFocus()
  })

  it('says that a chat was not found', async () => {
    answerGet(`/conversations/${CHAT_ID}`, () => refusal(404, 'NOT_FOUND'))
    openAs(chatPath('admin'), { roles: ['admin'], accounts: [], chat: true })

    expect(await screen.findByText('This was not found')).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('tries again after an error', async () => {
    chat = new FakeChat({}, [message()])
    let isDown = true
    answerGet(`/conversations/${CHAT_ID}`, () =>
      isDown ? refusal(403, 'PERMISSION_DENIED') : Response.json(chat.now),
    )
    openAs(chatPath('admin'), { roles: ['admin'], accounts: [], chat: true })
    await screen.findByText('This could not be loaded')
    isDown = false

    await press('Try again')

    await loaded()
    expect(await log().findByText('An old question.')).toBeInTheDocument()
  })

  it('goes to the area that the chat belongs to', async () => {
    await show({ area: 'customer' }, [message()], { roles: ['admin', 'customer'] })
    window.history.replaceState(null, '', '/')
    expect(await log().findByText('An old question.')).toBeInTheDocument()
  })

  it('does not exist while the chat is off', async () => {
    const asked = answerGet('/conversations/:id', () => refusal(404, 'NOT_FOUND'))
    openAs(chatPath('admin'), { roles: ['admin'], accounts: [] })

    await heading('Page not found')
    expect(asked).toHaveLength(0)
    expect(screen.queryByRole('link', { name: 'Assistant' })).toBeNull()
  })
})

it('starts a new chat once', async () => {
  const opened = answerPost('/conversations', () => Response.json(conversation(), { status: 201 }))
  chat = new FakeChat()
  openAs('/admin/conversations', { roles: ['admin'], accounts: [], chat: true })
  await heading('Assistant')

  await press('New chat')

  await heading('New chat')
  expect(window.location.pathname).toBe(chatPath('admin'))
  expect(opened).toEqual([{ key: expect.any(String), body: { scope: 'general', area: 'admin' } }])
})
