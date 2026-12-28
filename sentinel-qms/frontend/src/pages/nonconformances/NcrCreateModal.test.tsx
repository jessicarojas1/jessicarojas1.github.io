import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NcrCreateModal } from './NcrCreateModal';

const mutateAsync = vi.fn();

vi.mock('@/hooks', () => ({
  ncrHooks: { useCreate: () => ({ mutateAsync, isPending: false, isError: false, error: null }) },
}));
vi.mock('@/lib/toast', () => ({ useToast: () => ({ notify: vi.fn() }) }));

describe('NcrCreateModal validation', () => {
  beforeEach(() => {
    mutateAsync.mockReset();
    mutateAsync.mockResolvedValue({ id: '7', ncr_number: 'NCR-7' });
  });

  it('blocks submission and shows the schema messages when required fields are empty', async () => {
    render(<NcrCreateModal open onClose={vi.fn()} onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Create NCR' }));

    expect(await screen.findByText('Title is required')).toBeInTheDocument();
    expect(screen.getByText('Describe the nonconformance')).toBeInTheDocument();
    expect(mutateAsync).not.toHaveBeenCalled();
  });

  it('submits the quantity as a number', async () => {
    const onCreated = vi.fn();
    render(<NcrCreateModal open onClose={vi.fn()} onCreated={onCreated} />);
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: 'Cracked weld' } });
    fireEvent.change(screen.getByLabelText(/Description/), { target: { value: 'Crack at joint 4' } });
    fireEvent.change(screen.getByLabelText(/Quantity affected/), { target: { value: '12' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create NCR' }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('7'));
    expect(mutateAsync).toHaveBeenCalledWith(
      expect.objectContaining({ severity: 'minor', source: 'production', quantity_affected: 12 }),
    );
  });
});
