-- ALTYN 1-3-9 matrix: deterministic first-pass test contract.
-- One Mint: 150 units = 15 referrer + up to 135 matrix + system remainder.
-- Existing queue is processed before the new participant is appended.

local LEVELS = {
    { amount = 5, required = 1 },
    { amount = 15, required = 3 },
    { amount = 45, required = 9 },
    { amount = 60, required = 27 }
}

local function copy_queue(queue)
    local result = {}
    for i, item in ipairs(queue or {}) do
        result[i] = {
            address = item.address,
            level = item.level,
            paid = item.paid
        }
    end
    return result
end

function execute(input)
    local event = input.event or {}
    local state = input.state or {}
    local participant = event.participant
    local referrer = event.referrer
    local mint_number = (state.mint_number or 0) + 1

    if type(participant) ~= "string" or participant == "" then
        return { accepted = false }
    end
    if type(referrer) ~= "string" or referrer == "" then
        return { accepted = false }
    end

    local queue = copy_queue(state.matrix_queue or {})
    local allocations = {
        { recipient = referrer, asset = "ZER", amount_units = 15 }
    }
    local matrix_paid = 0
    local processed = {}

    -- At most four existing queue positions are serviced per Mint.
    local slots = math.min(#queue, 4)
    for i = 1, slots do
        local member = queue[i]
        local level = member.level or 1
        local paid = member.paid or 0
        local rule = LEVELS[level]

        if rule then
            table.insert(allocations, {
                recipient = member.address,
                asset = "ZER",
                amount_units = rule.amount
            })
            matrix_paid = matrix_paid + rule.amount
            paid = paid + 1
            if paid >= rule.required and level < 4 then
                level = level + 1
                paid = 0
            end
            member.level = level
            member.paid = paid
            table.insert(processed, {
                address = member.address,
                level_paid = (level == 1 and 1 or level - (paid == 0 and 1 or 0)),
                amount_units = rule.amount,
                progress = paid,
                next_level = level
            })
        end
    end

    if matrix_paid > 135 then
        return { accepted = false }
    end

    -- A participant enters only after this Mint's existing queue was serviced.
    local already_queued = false
    for _, member in ipairs(queue) do
        if member.address == participant then
            already_queued = true
        end
    end
    if not already_queued then
        table.insert(queue, { address = participant, level = 1, paid = 0 })
    end

    local system_retained = 135 - matrix_paid
    local cumulative_system = (state.system_retained or 0) + system_retained
    local cumulative_minted = (state.total_minted or 0) + 150
    local cumulative_referrer = (state.total_referrer or 0) + 15
    local cumulative_matrix = (state.total_matrix_paid or 0) + matrix_paid

    return {
        accepted = true,
        allocations = allocations,
        state_updates = {
            mint_number = mint_number,
            matrix_queue = queue,
            system_retained = cumulative_system,
            total_minted = cumulative_minted,
            total_referrer = cumulative_referrer,
            total_matrix_paid = cumulative_matrix,
            last_mint = {
                mint_number = mint_number,
                participant = participant,
                referrer = referrer,
                matrix_paid = matrix_paid,
                system_retained = system_retained,
                processed = processed
            }
        }
    }
end
